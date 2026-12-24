"""Run one read-only agent decision with a scripted or hosted model."""

import argparse
import asyncio
import os
import re
from typing import Literal

import httpx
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


async def decide(message: str) -> Decision:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise ValueError("Set OPENAI_API_KEY in your terminal or run with --demo.")

    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.post(
            "https://api.openai.com/v1/responses",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": os.getenv("OPENAI_MODEL", "gpt-5-mini"),
                "store": False,
                "instructions": (
                    "You can only check order details. Choose get_order for a lookup "
                    "with one explicit numeric order ID. Copy the ID exactly. "
                    "Choose clarify when the ID is missing or ambiguous. "
                    "Choose unsupported for other requests, including refunds."
                ),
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


async def execute(message: str, decision: Decision) -> str:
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
        transport=httpx.ASGITransport(app=app), base_url="http://shop"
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
    mode.add_argument("--live", metavar="MESSAGE", help="Send a synthetic request to OpenAI")
    args = parser.parse_args()
    try:
        for message in EXAMPLES if args.demo else [args.live]:
            decision = EXAMPLES[message] if args.demo else await decide(message)
            print("User:", message)
            print("Scripted decision:" if args.demo else "Model decision:", decision.model_dump_json())
            print("Agent:", await execute(message, decision))
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        parser.exit(1, f"Lookup failed: {exc}\n")


if __name__ == "__main__":
    asyncio.run(main())
