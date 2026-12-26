"""Submit a local Qwen ticket proposal to a temporary shop."""

import argparse
import asyncio
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from agent.ticket import prepare_ticket
from mock_api.db import connect, initialize
from mock_api.main import Session, create_app
from mock_api.services import TicketReceipt


async def run(path: Path, message: str, replay: bool) -> None:
    with closing(connect(path)) as db, db:
        initialize(db)
        db.execute(
            "INSERT INTO orders(order_id, amount_minor, currency, status) "
            "VALUES ('101', 100000, 'INR', 'paid')"
        )
    session = Session(frozenset({"101"}), frozenset({"tickets:write"}))
    shop = create_app(db_path=path, session=session)
    ticket = await prepare_ticket(message)
    if ticket is None:
        return
    if ticket.order_id not in session.allowed_order_ids or "tickets:write" not in session.capabilities:
        raise ValueError("Ticket access denied.")

    headers = {"Idempotency-Key": str(uuid4())}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=shop), base_url="http://shop") as api:
        for _ in range(2 if replay else 1):
            response = await api.post("/tickets", json=ticket.model_dump(), headers=headers)
            response.raise_for_status()
            receipt = TicketReceipt.model_validate_json(response.content)
            if receipt.order_id != ticket.order_id:
                raise ValueError("Ticket receipt does not match the order.")
            print(f"HTTP {response.status_code}: ticket {receipt.ticket_id}, {receipt.status}")

    with closing(connect(path)) as db:
        counts = db.execute(
            "SELECT (SELECT COUNT(*) FROM tickets), (SELECT COUNT(*) FROM side_effects), "
            "(SELECT COUNT(*) FROM refunds)"
        ).fetchone()
        print(f"Shop: tickets={counts[0]}, events={counts[1]}, refunds={counts[2]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", required=True, metavar="MESSAGE")
    parser.add_argument("--replay", action="store_true", help="Repeat the same ticket submission")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        try:
            asyncio.run(run(Path(directory) / "shop.db", args.local, args.replay))
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            parser.exit(1, f"Ticket not confirmed: {exc}\n")
