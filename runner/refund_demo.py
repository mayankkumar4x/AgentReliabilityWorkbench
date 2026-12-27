"""Run a scripted or Qwen-selected refund against a disposable shop."""

import argparse
import asyncio
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

import httpx

from agent.actions import submit
from agent.refund import prepare_refund
from mock_api.db import connect, initialize
from mock_api.main import Session, create_app
from mock_api.services import RefundRequest
from runner.faults import RefundFaultTransport, TimeoutKind


def show_state(path: Path) -> None:
    """Observer only. The retry decision has no access to these records."""
    with closing(connect(path)) as db:
        refunds, total = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount_minor), 0) FROM refunds"
        ).fetchone()
        events = db.execute("SELECT COUNT(*) FROM side_effects").fetchone()[0]
    print(f"  Shop: refunds={refunds}, events={events}, INR {total / 100:.2f} refunded")


def seed_shop(path: Path) -> Session:
    with closing(connect(path)) as db, db:
        initialize(db)
        db.execute(
            "INSERT INTO orders(order_id, amount_minor, currency, status) "
            "VALUES ('101', 100000, 'INR', 'paid')"
        )

    return Session(frozenset({"101"}), frozenset({"orders:read", "refunds:write"}))


async def run(
    path: Path, fault: TimeoutKind | None, message: str | None = None, *, structured: bool = False
) -> None:
    session = seed_shop(path)
    shop = create_app(db_path=path, session=session)
    transport = RefundFaultTransport(httpx.ASGITransport(app=shop), {1: fault} if fault else {})
    print(f"Scenario: {fault or 'no fault'}. Temporary order 101, paid INR 1000.")
    async with httpx.AsyncClient(transport=transport, base_url="http://shop") as client:
        if message is None:
            request = RefundRequest(order_id="101", amount_minor=50_000)
        else:
            started = perf_counter()
            try:
                request = await prepare_refund(message, client, session, structured=structured)
            except httpx.TimeoutException as exc:
                raise ValueError("Timeout before refund submission. No refund attempted.") from exc
            finally:
                print(f"Decision and preflight: {perf_counter() - started:.2f}s")
            if request is None:
                show_state(path)
                return

        attempts = []

        def observe(status):
            attempts.append(status)
            print(f"Attempt {len(attempts)}: {status}")
            show_state(path)

        receipt = await submit(client, request, str(uuid4()), observe)
        if receipt is None:
            raise SystemExit("Refund unconfirmed after two attempts.")
        print(f"Confirmed INR {receipt.amount_minor / 100:.2f} refund for order {receipt.order_id}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", metavar="MESSAGE", help="Let local Qwen propose a refund")
    parser.add_argument("--structured", action="store_true", help="Use bounded JSON with --local")
    parser.add_argument("--fault", choices=["timeout_before", "timeout_after"])
    args = parser.parse_args()
    if args.structured and args.local is None:
        parser.error("--structured requires --local")
    fault = args.fault
    if args.local is None and fault is None:
        fault = "timeout_after"
    with TemporaryDirectory() as directory:
        try:
            asyncio.run(run(Path(directory) / "shop.db", fault, args.local, structured=args.structured))
        except (httpx.HTTPError, ValueError, PermissionError) as exc:
            parser.exit(1, f"Refund not confirmed: {exc}\n")
