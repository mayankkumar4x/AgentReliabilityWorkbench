"""Validate a local model's proposed INR refund before authorizing a write."""

import re
from decimal import Decimal
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from agent.lookup import NoArgs, OllamaFunction, local_function
from agent.structured import ask_structured
from mock_api.main import Session
from mock_api.services import OrderDetails, RefundRequest


AMOUNT = r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})(?:\.[0-9]{1,2})?"


class RefundArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    order_id: str = Field(pattern=r"^[0-9]+$")
    amount_inr: str = Field(pattern=rf"^{AMOUNT}$")


TOOLS = [
    {"name": name, "description": description, "parameters": schema.model_json_schema()}
    for name, description, schema in [
        ("issue_refund", "Propose a refund. Copy the rupee amount as a decimal string.", RefundArgs),
        ("clarify", "Ask for a missing amount, order number or confirmation.", NoArgs),
        ("unsupported", "Decline any other action.", NoArgs),
    ]
]

# Deliberately narrow first policy. Questions, negations and compound requests
# must never turn into a write, even if the model proposes one.
COMMAND = re.compile(
    rf"(?:please\s+)?refund\s+(?:INR|Rs\.?|₹)\s*(?P<amount>{AMOUNT})"
    r"\s+(?:from|for|on)\s+(?:my\s+)?order\s*#?\s*(?P<order>[0-9]+)[.!]?",
    re.IGNORECASE,
)


class RefundDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: Literal["issue_refund", "clarify", "unsupported"]
    order_id: str
    amount_inr: str


async def structured_decision(message: str) -> OllamaFunction:
    """Ask for one bounded JSON decision instead of native tool calls."""
    instructions = (
        "Choose issue_refund only for a direct refund request with an explicit order "
        "number and INR amount. Copy both as strings in rupees without commas. "
        "For questions or missing details choose clarify. For negations or unrelated "
        "requests choose unsupported. Use empty strings for missing fields."
    )
    decision = await ask_structured(message, instructions, RefundDecision)
    arguments = decision.model_dump(exclude={"name"}) if decision.name == "issue_refund" else {}
    return OllamaFunction(name=decision.name, arguments=arguments)


async def native_decision(message: str) -> OllamaFunction:
    return await local_function(
        message,
        "Call exactly one tool. Only propose issue_refund for a direct refund command "
        "with one order ID and an explicit INR amount. Copy both as strings, in rupees "
        "not paise. For questions or missing details choose clarify. For negations "
        "and unrelated requests choose unsupported.",
        TOOLS,
    )


async def prepare_refund(
    message: str, client: httpx.AsyncClient, session: Session, *, structured: bool = False
) -> RefundRequest | None:
    decide = structured_decision if structured else native_decision
    call = await decide(message)
    print("Qwen proposed:", call.name, call.arguments)
    return await validate_refund(message, call, client, session)


async def validate_refund(
    message: str, call: OllamaFunction, client: httpx.AsyncClient, session: Session
) -> RefundRequest | None:
    if call.name in ("clarify", "unsupported"):
        NoArgs.model_validate(call.arguments)
        print("Please specify the order and amount." if call.name == "clarify" else "Request declined.")
        return None
    if call.name != "issue_refund":
        raise ValueError("Unexpected tool.")

    args = RefundArgs.model_validate(call.arguments)
    match = COMMAND.fullmatch(message.strip())
    # Remove separators only after validating their placement in both inputs.
    amount = Decimal(args.amount_inr.replace(",", ""))
    if not match or match["order"] != args.order_id or Decimal(match["amount"].replace(",", "")) != amount:
        raise ValueError("Cannot confirm the command. Specify one INR amount and one order number.")
    request = RefundRequest(order_id=args.order_id, amount_minor=int(amount * 100))
    return await authorize_refund(request, client, session)


async def authorize_refund(
    request: RefundRequest, client: httpx.AsyncClient, session: Session
) -> RefundRequest:
    """Check shop policy after the caller has established the customer's intent."""
    if request.order_id not in session.allowed_order_ids or not {
        "orders:read", "refunds:write"
    }.issubset(session.capabilities):
        raise PermissionError("Order access denied.")

    response = await client.get(f"/orders/{request.order_id}")
    response.raise_for_status()
    order = OrderDetails.model_validate_json(response.content)
    if order.order_id != request.order_id or order.currency != "INR" or order.status != "paid":
        raise ValueError("Expected a matching paid INR order.")
    if request.amount_minor > order.remaining_minor:
        raise ValueError("Refund exceeds the remaining balance.")
    return request
