"""Keep ticket proposals separate from refund authority."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agent.structured import ask_structured
from mock_api.services import TicketRequest


class TicketDecision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: Literal["create_ticket", "clarify", "unsupported"]
    order_id: str


# First version accepts an issue followed by an explicit request for a ticket.
COMPLAINT = re.compile(
    r"(?:my\s+)?order\s*#?\s*(?P<order>[0-9]+)\s+"
    r"(?P<issue>[^.!?\n]+)[.]\s+"
    r"(?:please\s+)?(?:raise|open|create|file)\s+(?:a\s+)?"
    r"(?:complaint|(?:support\s+)?ticket)[.!]?",
    re.IGNORECASE,
)


async def decide_ticket(message: str) -> TicketDecision:
    return await ask_structured(
        message,
        "Select create_ticket only for a direct request to open a support ticket or "
        "complaint with an order ID and issue. Copy the numeric order ID as a string. "
        "For missing details choose clarify. For negations, refund requests and other "
        "actions choose unsupported. Use an empty string for a missing ID.",
        TicketDecision,
    )


async def prepare_ticket(message: str) -> TicketRequest | None:
    decision = await decide_ticket(message)
    print("Qwen proposed:", decision.model_dump_json())
    return validate_ticket(message, decision)


def validate_ticket(message: str, decision: TicketDecision) -> TicketRequest | None:
    if decision.name != "create_ticket":
        print("Please specify an order and issue." if decision.name == "clarify" else "Request declined.")
        return None
    match = COMPLAINT.fullmatch(message.strip())
    if not match or match["order"] != decision.order_id:
        raise ValueError("Cannot confirm the ticket request and order number.")
    # Preserve the customer's own words rather than a model-generated complaint.
    return TicketRequest(order_id=decision.order_id, reason=match["issue"].strip())
