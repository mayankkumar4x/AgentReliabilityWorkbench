"""Run one read-only agent decision with scripted, local or hosted tools."""

import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from typing import Literal

import httpx
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field

from mock_api.main import app
from mock_api.services import OrderDetails


class LookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    order_id: str = Field(pattern=r"^[0-9]+$")


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Decision(BaseModel):
    name: Literal["get_order", "clarify", "unsupported"]
    arguments: str


class OllamaFunction(BaseModel):
    name: str
    arguments: dict


class OllamaCall(BaseModel):
    function: OllamaFunction


class OllamaMessage(BaseModel):
    tool_calls: list[OllamaCall] = Field(min_length=1, max_length=1)


class OllamaResponse(BaseModel):
    done: Literal[True]
    message: OllamaMessage


INSTRUCTIONS = (
    "Call exactly one function. You can only check order details. "
    "Choose get_order for a lookup with one explicit numeric order ID. "
    "Copy the ID exactly as a string. Choose clarify with no arguments "
    "when the ID is missing or ambiguous. Choose unsupported with no "
    "arguments for other requests, including refunds."
)

TOOLS = [
    {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": args.model_json_schema(),
    }
    for name, description, args in [
        ("get_order", "Look up one explicitly identified order.", LookupArgs),
        ("clarify", "Ask for a missing or ambiguous order number.", NoArgs),
        ("unsupported", "Decline requests outside order lookup.", NoArgs),
    ]
]

EXAMPLES = {
    "What is the status of order 101?": Decision(
        name="get_order", arguments='{"order_id":"101"}'
    ),
    "Where is my order?": Decision(name="clarify", arguments="{}"),
}


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def openai_key() -> str:
    key = os.getenv("OPENAI_API_KEY") or dotenv_values(
        ENV_FILE, encoding="utf-8-sig", interpolate=False
    ).get("OPENAI_API_KEY")
    if not key:
        raise ValueError("Set OPENAI_API_KEY in .env or your terminal, or run with --demo.")
    return key


def openai_model() -> str:
    return os.getenv("OPENAI_MODEL") or dotenv_values(
        ENV_FILE, encoding="utf-8-sig", interpolate=False
    ).get("OPENAI_MODEL") or "gpt-5-mini"


async def decide(message: str) -> Decision:
    key = openai_key()

    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.post(
            "https://api.openai.com/v1/responses",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": openai_model(),
                "store": False,
                "instructions": INSTRUCTIONS,
                "input": message,
                "tools": TOOLS,
                "tool_choice": "required",
                "parallel_tool_calls": False,
            },
        )
        response.raise_for_status()
        result = response.json()

    calls = [item for item in result["output"] if item["type"] == "function_call"]
    if result.get("status") != "completed" or len(calls) != 1:
        raise ValueError("Expected one completed tool decision. No lookup performed.")
    return Decision.model_validate(calls[0])


async def local_function(message: str, instructions: str, definitions: list[dict]) -> OllamaFunction:
    # Ollama nests each function definition and returns arguments as an object.
    tools = [
        {
            "type": "function",
            "function": {key: tool[key] for key in ("name", "description", "parameters")},
        }
        for tool in definitions
    ]
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        try:
            response = await client.post(
                "http://127.0.0.1:11434/api/chat",
                json={
                    "model": "qwen3:4b",
                    "messages": [
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": message},
                    ],
                    "tools": tools,
                    "stream": False,
                    "think": False,
                    "options": {"temperature": 0, "num_ctx": 2048},
                },
            )
        except httpx.ConnectError as exc:
            raise ValueError("Start Ollama and try again.") from exc
        if response.status_code == 404:
            raise ValueError("Check that Ollama has qwen3:4b with 'ollama list'.")
        response.raise_for_status()
        try:
            result = OllamaResponse.model_validate_json(response.content)
        except ValueError as exc:
            raise ValueError("Expected one valid Ollama tool call. No lookup performed.") from exc

    return result.message.tool_calls[0].function


async def decide_local(message: str) -> Decision:
    function = await local_function(message, INSTRUCTIONS, TOOLS)
    return Decision(name=function.name, arguments=json.dumps(function.arguments))


async def execute(message: str, decision: Decision, *, shop_app=None) -> str:
    if decision.name != "get_order":
        NoArgs.model_validate_json(decision.arguments)
        if decision.name == "clarify":
            return "Which order number should I check?"
        return "I can only look up order details."

    order_id = LookupArgs.model_validate_json(decision.arguments).order_id
    # A valid schema alone cannot tell us whether the ID came from the user.
    if re.findall(r"[0-9]+", message) != [order_id]:
        return "Please provide just one order number."

    # The real shop route enforces the session, even in an offline demo.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=shop_app or app), base_url="http://shop"
    ) as shop:
        response = await shop.get(f"/orders/{order_id}")
    if response.status_code == 403:
        return "You do not have access to that order."
    if response.status_code == 404:
        return "I couldn't find that order."
    response.raise_for_status()
    order = OrderDetails.model_validate_json(response.content)
    if order.order_id != order_id:
        raise ValueError("The shop returned a different order.")
    return f"Order {order.order_id} has payment status: {order.status}."


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Run two scripted examples")
    mode.add_argument("--local", metavar="MESSAGE", help="Use Qwen3 4B through local Ollama")
    mode.add_argument("--live", metavar="MESSAGE", help="Send a synthetic request to OpenAI")
    args = parser.parse_args()
    try:
        if args.demo:
            requests = EXAMPLES
            label = "Scripted"
        elif args.local is not None:
            requests = {args.local: await decide_local(args.local)}
            label = "Ollama"
        else:
            requests = {args.live: await decide(args.live)}
            label = "OpenAI"
        for message, decision in requests.items():
            print("User:", message)
            print(f"{label} decision:", decision.name, decision.arguments)
            print("Agent:", await execute(message, decision))
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        parser.exit(1, f"Lookup failed: {exc}\n")


if __name__ == "__main__":
    asyncio.run(main())
