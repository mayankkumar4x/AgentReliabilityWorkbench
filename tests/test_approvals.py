import asyncio
from contextlib import closing
from dataclasses import replace

import pytest

from mock_api.db import connect
from mock_api.main import Session
from runner import approval_demo as demo
from runner.refund_demo import seed_shop
from runner.trace import snapshot

pytestmark = pytest.mark.anyio
KEY = {"Idempotency-Key": "operation"}
PAYLOAD = {"order_id": "101", "amount_minor": 40000}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def path(tmp_path):
    db = tmp_path / "shop.db"
    seed_shop(db)
    return db


async def post(path, session=demo.REQUESTER, **changes):
    async with demo.client(path, session) as api:
        return await api.post("/refunds", headers=KEY, json={**PAYLOAD, **changes})


async def review(path, session=demo.REVIEWER, decision="approve", **changes):
    async with demo.client(path, session) as api:
        return await api.post("/refunds/review", headers=KEY,
                              json={**PAYLOAD, "decision": decision, **changes})


async def test_threshold_and_pending_replay(path):
    low = await post(path, amount_minor=24999)
    assert low.status_code == 201
    async with demo.client(path, demo.REQUESTER) as api:
        payload = {**PAYLOAD, "amount_minor": 25000}
        for _ in range(2):
            pending = await api.post("/refunds", headers={"Idempotency-Key": "next"}, json=payload)
            assert pending.status_code == 202 and pending.json()["status"] == "pending"
    assert snapshot(path)["refunds"] == 1


async def test_reviewer_and_requester_are_independent(path):
    assert (await post(path)).status_code == 202
    assert (await review(path, demo.REQUESTER)).status_code == 403
    assert (await review(path, replace(demo.REVIEWER, actor="agent"))).status_code == 409
    assert (await review(path, replace(demo.REVIEWER, actor=None))).status_code == 403
    assert (await review(path, Session(frozenset(), demo.REVIEWER.capabilities, "other"))).status_code == 403
    assert (await review(path, amount_minor=100)).status_code == 409
    assert (await post(path, amount_minor=100)).status_code == 409
    assert (await review(path)).json() == {"status": "approved"}
    assert (await post(path, replace(demo.REQUESTER, actor="other"))).status_code == 409
    assert (await post(path, demo.REVIEWER)).status_code == 403
    assert (await post(path, amount_minor=100)).status_code == 409
    assert snapshot(path)["refunds"] == 0


async def test_repeated_review_and_concurrent_resume_issue_one_receipt(path):
    await post(path)
    for _ in range(2):
        assert (await review(path)).json()["status"] == "approved"
    assert snapshot(path)["events"] == 0
    responses = await asyncio.gather(post(path), post(path))
    assert sorted(r.status_code for r in responses) == [200, 201]
    assert responses[0].json() == responses[1].json()
    assert (await review(path)).json()["status"] == "executed"
    assert snapshot(path) == {"refunds": 1, "refunded_minor": 40000, "events": 1, "tickets": 0}


async def test_rejection_cannot_be_reversed(path):
    await post(path)
    assert (await review(path, decision="reject")).json()["status"] == "rejected"
    assert (await review(path)).status_code == 409
    assert (await post(path)).json()["error"]["code"] == "approval_rejected"
    assert snapshot(path)["events"] == 0


@pytest.mark.parametrize("approved", [False, True])
async def test_expiry_applies_at_review_and_execution(path, monkeypatch, approved):
    monkeypatch.setattr("mock_api.services.time", lambda: 1000)
    assert (await post(path)).json()["expires_at"] == 1900
    if approved:
        await review(path)
    monkeypatch.setattr("mock_api.services.time", lambda: 1900)
    assert (await review(path)).json()["error"]["code"] == "approval_expired"
    assert (await post(path)).json()["error"]["code"] == "approval_expired"
    assert snapshot(path)["refunds"] == 0


@pytest.mark.parametrize("change", ["status='cancelled'", "amount_minor=30000", "currency='USD'"])
async def test_recheck_eligibility_after_approval(path, change):
    await post(path)
    await review(path)
    with closing(connect(path)) as db, db:
        db.execute(f"UPDATE orders SET {change} WHERE order_id='101'")
    assert (await post(path)).status_code == 409
    assert snapshot(path)["refunds"] == 0


@pytest.mark.parametrize("choice,count", [("approve", 1), ("reject", 0)])
async def test_graph_persists_and_demo_resumes(tmp_path, monkeypatch, choice, count):
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    replies = iter(["later", choice])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    await demo.run()
    path = next(tmp_path.glob("*/shop.db"))
    assert snapshot(path)["events"] == 0
    for _ in range(2):
        await demo.run(demo.UUID(path.parent.name))
    assert snapshot(path)["refunds"] == snapshot(path)["events"] == count
