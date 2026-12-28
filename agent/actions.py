"""Execute validated shop writes without access to evaluation labels."""

import asyncio
from collections.abc import Callable

import httpx

from mock_api.services import PendingApproval, RefundReceipt, RefundRequest, TicketReceipt, TicketRequest


async def submit(
    client: httpx.AsyncClient,
    request: RefundRequest | TicketRequest,
    key: str,
    observe: Callable[[int | str], None],
    *,
    replay_ticket: bool = False,
) -> RefundReceipt | TicketReceipt | PendingApproval | None:
    """Retry a timed-out refund once. None means no confirmed receipt."""
    refund = isinstance(request, RefundRequest)
    route = "/refunds" if refund else "/tickets"
    payload = request.model_dump()
    headers = {"Idempotency-Key": key}
    first_ticket = None
    for attempt in (1, 2):
        try:
            response = await client.post(route, json=payload, headers=headers)
        except httpx.ReadTimeout:
            observe("timeout")
            if refund and attempt == 1:
                await asyncio.sleep(0.25)
                continue
            return first_ticket

        observe(response.status_code)
        response.raise_for_status()
        if refund:
            if response.status_code == 202:
                pending = PendingApproval.model_validate_json(response.content)
                if (pending.order_id, pending.amount_minor) != (request.order_id, request.amount_minor):
                    raise ValueError("Approval does not match the request")
                return pending
            receipt = RefundReceipt.model_validate_json(response.content)
            if (receipt.order_id, receipt.amount_minor, receipt.currency) != (
                request.order_id, request.amount_minor, "INR"
            ):
                raise ValueError("Refund receipt does not match the request")
            return receipt

        ticket = TicketReceipt.model_validate_json(response.content)
        if ticket.order_id != request.order_id or (first_ticket and first_ticket != ticket):
            raise ValueError("Ticket receipt does not match the request or original receipt")
        if not replay_ticket or attempt == 2:
            return ticket
        first_ticket = ticket
