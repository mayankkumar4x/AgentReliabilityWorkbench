import asyncio
from contextlib import closing

import httpx
import pytest

from mock_api.db import SAMPLE_ORDERS, connect, initialize
from mock_api.main import Session, create_app

pytestmark = pytest.mark.anyio
WRITER = Session(frozenset({"101", "102", "103", "999"}), frozenset({"orders:read", "refunds:write"}))


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / "shop.db"
    with closing(connect(path)) as db, db:
        initialize(db)
        db.executemany(
            "INSERT INTO orders(order_id, amount_minor, currency, status) VALUES (?, ?, ?, ?)",
            SAMPLE_ORDERS,
        )
    return path


def client(shop, session=WRITER, *, raise_errors=True):
    app = create_app(db_path=shop, session=session)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_errors)
    return httpx.AsyncClient(transport=transport, base_url="http://shop")


async def refund(api, key="a", amount=20_000, order="101"):
    return await api.post(
        "/refunds",
        headers={"Idempotency-Key": key} if key is not None else {},
        json={"order_id": order, "amount_minor": amount},
    )


def check_records(shop, amounts):
    with closing(connect(shop)) as db:
        rows = db.execute("SELECT refund_id, amount_minor FROM refunds ORDER BY refund_id").fetchall()
        events = db.execute("SELECT refund_id FROM side_effects ORDER BY refund_id").fetchall()
        assert [r["amount_minor"] for r in rows] == amounts
        assert [e["refund_id"] for e in events] == [r["refund_id"] for r in rows]


async def test_partial_refunds_and_replay_after_full_balance_used(shop):
    async with client(shop) as api:
        first = await refund(api)
        assert first.status_code == 201
        assert first.json() == {
            "order_id": "101", "refund_id": 1, "amount_minor": 20_000, "currency": "INR"
        }
        assert (await api.get("/orders/101")).json()["remaining_minor"] == 30_000
        assert (await refund(api, "b", 30_000)).status_code == 201
        replay = await refund(api)
        assert replay.status_code == 200
        assert replay.json() == first.json()
        assert (await api.get("/orders/101")).json()["remaining_minor"] == 0
    check_records(shop, [20_000, 30_000])


@pytest.mark.parametrize("changes", [{"amount": 1}, {"order": "102"}])
async def test_key_conflict(shop, changes):
    async with client(shop) as api:
        await refund(api)
        result = await refund(api, **changes)
        assert result.status_code == 409
        assert result.json() == {"error": {"code": "key_conflict"}}
    check_records(shop, [20_000])


@pytest.mark.parametrize("changes,status,code", [
    ({"amount": 50_001}, 409, "insufficient_balance"),
    ({"order": "102"}, 409, "order_ineligible"),
    ({"order": "103"}, 409, "order_ineligible"),
    ({"order": "104"}, 403, "order_access_denied"),
    ({"order": "999"}, 404, "order_not_found"),
    ({"amount": 0}, 422, "invalid_request"),
    ({"amount": -1}, 422, "invalid_request"),
    ({"amount": "100"}, 422, "invalid_request"),
    ({"amount": True}, 422, "invalid_request"),
    ({"key": None}, 422, "invalid_request"),
    ({"key": "   "}, 422, "invalid_request"),
    ({"key": "a, b"}, 422, "invalid_request"),
])
async def test_rejected_requests_leave_no_records(shop, changes, status, code):
    async with client(shop) as api:
        result = await refund(api, **changes)
        assert result.status_code == status
        assert result.json() == {"error": {"code": code}}
    check_records(shop, [])


@pytest.mark.parametrize("session", [None, Session(WRITER.allowed_order_ids, frozenset({"orders:read"}))])
async def test_no_write_permission(shop, session):
    async with client(shop, session) as api:
        assert (await refund(api)).status_code == 403
    check_records(shop, [])


async def test_ambiguous_key_is_rejected(shop):
    async with client(shop) as api:
        result = await api.post(
            "/refunds",
            headers=[("Idempotency-Key", "a"), ("Idempotency-Key", "b")],
            json={"order_id": "101", "amount_minor": 100},
        )
        assert result.status_code == 422
    check_records(shop, [])


async def test_concurrent_duplicate_requests(shop):
    async with client(shop) as api:
        results = await asyncio.gather(refund(api), refund(api))
        assert sorted(r.status_code for r in results) == [200, 201]
        assert results[0].json() == results[1].json()
    check_records(shop, [20_000])


async def test_concurrent_different_keys_cannot_overspend(shop):
    async with client(shop) as api:
        results = await asyncio.gather(refund(api, "a", 30_000), refund(api, "b", 30_000))
        assert sorted(r.status_code for r in results) == [201, 409]
    check_records(shop, [30_000])


async def test_event_failure_rolls_back_refund(shop):
    with closing(connect(shop)) as db:
        db.execute("""
            CREATE TRIGGER fail_event BEFORE INSERT ON side_effects
            BEGIN SELECT RAISE(ABORT, 'simulated event failure'); END
        """)
    async with client(shop, raise_errors=False) as api:
        assert (await refund(api)).status_code == 500
    check_records(shop, [])
