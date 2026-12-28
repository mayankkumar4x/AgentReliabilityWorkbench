"""Review a simulated high-value refund, optionally across two CLI sessions."""

import argparse
import asyncio
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from agent.actions import submit
from agent.clarification import build_refund_graph
from mock_api.db import connect
from mock_api.main import Session, create_app
from mock_api.services import RefundReceipt, RefundRequest
from runner.refund_demo import seed_shop, show_state

ROOT = Path(__file__).resolve().parents[1] / "runs" / "approvals"
THRESHOLD = 25_000
REQUESTER = Session(frozenset({"101"}), frozenset({"orders:read", "refunds:write"}), "agent")
REVIEWER = Session(frozenset({"101"}), frozenset({"refunds:approve"}), "supervisor")


def client(path, session):
    app = create_app(db_path=path, session=session, approval_threshold=THRESHOLD)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://shop")


async def start(path, key):
    seed_shop(path)
    async with client(path, REQUESTER) as api:
        graph = build_refund_graph(api, REQUESTER)
        state = await graph.ainvoke({"message": "Refund INR 400 for order 101."},
                                   {"configurable": {"thread_id": key}})
        if state["status"] != "pending_approval":
            raise RuntimeError("Expected a pending refund")


async def review(path, key):
    with closing(connect(path)) as db:
        row = db.execute("SELECT * FROM refund_approvals WHERE idempotency_key=?", (key,)).fetchone()
    if not row:
        raise ValueError("No matching approval request.")
    request = RefundRequest(order_id=row["order_id"], amount_minor=row["amount_minor"])
    print(f"Requester {row['requester']} | Order {request.order_id} | INR {request.amount_minor / 100:.2f}")
    print("Recorded status:", row["status"])
    show_state(path)
    if row["status"] in ("executed", "rejected"):
        return
    expires = datetime.fromtimestamp(row["expires_at"], timezone.utc)
    if datetime.now(timezone.utc) >= expires:
        print("Approval expired. No refund issued.")
        return
    print("Expires:", expires.astimezone().isoformat())
    print(f"Resume command: python -m runner.approval_demo --resume {key}")
    if row["status"] == "pending":
        try:
            choice = input("Supervisor (simulated) [approve/reject/later]: ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            choice = "later"
        if choice not in ("approve", "reject"):
            print("Left pending. No refund issued.")
            return
        async with client(path, REVIEWER) as api:
            response = await api.post("/refunds/review", headers={"Idempotency-Key": key},
                                      json={**request.model_dump(), "decision": choice})
            response.raise_for_status()
            print("Review:", response.json()["status"])
        if choice == "reject":
            show_state(path)
            return

    # Reuse the stored operation key even if the process stopped after approval.
    async with client(path, REQUESTER) as api:
        receipt = await submit(api, request, key, lambda code: print("Refund attempt:", code))
        if isinstance(receipt, RefundReceipt):
            print(f"Confirmed refund #{receipt.refund_id}.")
        else:
            print("Refund unconfirmed.")
    show_state(path)


async def run(resume: UUID | None = None):
    key = str(resume or uuid4())
    path = ROOT / key / "shop.db"
    print("Simulated shop only. Refunds of INR 250 or more require independent review.")
    if resume is None:
        path.parent.mkdir(parents=True)
        await start(path, key)
    elif not path.is_file():
        raise ValueError("Unknown demo ID.")
    await review(path, key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", type=UUID, help="Reopen the saved approval by ID")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.resume))
    except httpx.HTTPStatusError as exc:
        parser.exit(1, f"Shop declined request: {exc.response.json()['error']['code']}\n")
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
