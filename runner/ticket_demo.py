"""Submit a local Qwen ticket proposal to a temporary shop."""

import argparse
import asyncio
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from agent.actions import submit
from agent.ticket import prepare_ticket
from mock_api.db import connect, initialize
from mock_api.main import Session, create_app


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

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=shop), base_url="http://shop") as api:
        receipt = await submit(api, ticket, str(uuid4()), print, replay_ticket=replay)
        if receipt is None:
            raise SystemExit("Ticket unconfirmed.")
        print(f"Ticket {receipt.ticket_id}, {receipt.status}")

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
