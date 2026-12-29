from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from agent import local_chat, lookup, refund as refund_agent, ticket
from runner import studio, trace


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "ROOT", tmp_path)
    monkeypatch.setattr(studio.dashboard, "RUNS", tmp_path / "runs")
    with TestClient(studio.make_app(tmp_path / "shop.db"), headers={"X-Workbench": "1"}) as app:
        yield app


def post(web, route, code=200, **body):
    res = web.post("/api/" + route, json=body)
    assert res.status_code == code, res.text
    return res.json()


def purchase(web):
    data = dict(product="camera", quantity=2, key=str(uuid4()))
    order = post(web, "orders", **data)["order"]
    assert post(web, "orders", **data)["order"] == order
    data["quantity"] = 3
    post(web, "orders", 409, **data)
    return order


def test_order(web):
    assert "Storefront" in web.get("/").text
    assert web.post("/api/orders", headers={"X-Workbench": ""}).status_code == 403
    assert web.post("/api/orders", headers={"Origin": "https://example.org"}).status_code == 403
    post(web, "orders", 422, quantity=0, key=str(uuid4()), product="camera")
    order = purchase(web)
    post(web, f"orders/{order}/cancel")
    post(web, f"orders/{order}/pay", 409)
    order = purchase(web)
    post(web, f"orders/{order}/pay")
    post(web, f"orders/{order}/pay", 409)
    action = dict(order=order, action="lookup", key=str(uuid4()))
    assert "7998.00" in post(web, "agent", **action)["message"]
    post(web, "agent", 409, **action)
    post(web, "agent", 404, action="lookup", order="999", key=str(uuid4()))
    post(web, "agent", 422, action="ticket", order=order, key=str(uuid4()))
    post(web, "agent", action="ticket", order=order, key=str(uuid4()), message="Broken lens")
    state = web.get("/api/state").json()
    assert state["tickets"][0]["reason"] == "Broken lens"
    assert state["orders"][0]["paid_at"]
    assert state["orders"][1]["status"] == "cancelled"


def refund(web, amount, **options):
    order = purchase(web)
    post(web, f"orders/{order}/pay")
    ctx = dict(order=order, key=str(uuid4()))
    res = post(web, "agent", **ctx, action="refund", message=f"Refund order {order}.", **options)
    assert res["waiting"]
    ctx["action"] = "reply"
    assert post(web, "agent", **ctx, message="oops")["status"] == "invalid_amount"
    assert post(web, "agent", **ctx, message=str(amount))["status"] == "ready"
    result = post(web, "agent", **ctx, message="yes")
    post(web, "agent", 409, **ctx, message="yes")
    return ctx["key"], result


def test_retries_and_policy(web):
    assert refund(web, 200, fault="timeout_after")[1]["attempts"] == ["timeout", 200]
    assert refund(web, 100, fault="both")[1]["status"] == "unknown"
    assert refund(web, 400, policy="2026-02")[1]["status"] == "denied"
    assert len(web.get("/api/state").json()["refunds"]) == 2


@pytest.mark.parametrize("decision,status,count", [("approve", "executed", 1), ("reject", "rejected", 0)])
def test_review(web, decision, status, count):
    key, res = refund(web, 400)
    assert res["status"] == "pending_approval"
    assert not web.get("/api/state").json()["refunds"]
    post(web, "review", 404, key=str(uuid4()), decision=decision)
    for _ in range(2):
        assert post(web, "review", key=key, decision=decision)["status"] == status
    post(web, "review", 409, key=key, decision="reject" if count else "approve")
    state = web.get("/api/state").json()
    assert state["approvals"][0]["state"] == status
    assert len(state["refunds"]) == len(state["events"]) == count


def test_runs(web, monkeypatch):
    assert web.get("/dashboard").status_code == 404
    post(web, "benchmark", 403, mode="hosted", suite="safety")
    post(web, "benchmark", 422, mode="compare", suite="policy")
    for suite in ("refunds", "policy"):
        post(web, "benchmark", mode="scripted", suite=suite)
        assert web.get("/api/job").json()["state"] == "finished"
    assert sorted(r["summary"]["passed"] for r in web.get("/api/reports").json()) == [6, 12]
    assert web.get("/dashboard").status_code == 200
    assert not web.get("/api/state").json()["orders"]

    async def fail(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(studio.compare_refunds, "run", fail)
    post(web, "benchmark", mode="compare", suite="fresh")
    assert web.get("/api/job").json()["state"] == "error"


def test_disposable_tools(web):
    assert web.get("/api/health").json()["app"] == "agent-reliability-workbench"
    assert len(web.get("/api/catalog").json()) == 6
    for message, decision in lookup.EXAMPLES.items():
        result = post(web, "demo", task="lookup", engine="scripted", message=message)
        assert result["proposal"] == decision.name
    post(web, "demo", 422, task="lookup", engine="scripted", message="other")
    message = "Refund INR 200 for order 101."
    result = post(web, "demo", task="refund", engine="scripted", message=message, replay=True)
    assert [a["status"] for a in result["attempts"]] == [201, 200]
    assert result["shop"]["refunds"] == result["shop"]["events"] == 1
    lost = post(web, "demo", task="refund", engine="scripted", message=message, fault="both")
    assert lost["message"].startswith("Unknown")
    assert [a["refunds"] for a in lost["attempts"]] == [1, 1]
    for msg in ("Refund order 101.", "Do not refund order 101."):
        assert post(web, "demo", task="refund", engine="scripted", message=msg)["attempts"] == []
    issue = "My order 101 arrived damaged. Please raise a complaint."
    result = post(web, "demo", task="ticket", message=issue, engine="scripted", replay=True)
    assert [a["status"] for a in result["attempts"]] == [201, 200]
    assert result["shop"]["tickets"] == result["shop"]["events"] == 1
    post(web, "demo", 403, task="ticket", message=issue.replace("101", "102"), engine="scripted")
    post(web, "demo", 422, task="refund", engine="scripted", message=message.replace("200", "1200"))
    assert web.get("/api/state").json()["orders"] == []


def test_practice_never_writes(web):
    order = purchase(web)
    post(web, f"orders/{order}/pay")
    ctx = dict(order=order, key=str(uuid4()))
    result = post(web, "agent", **ctx, action="refund", message=f"Refund order {order}.", practice=True)
    assert result["waiting"]
    result = post(web, "agent", **ctx, action="reply", message="400")
    assert result["status"] == "ready" and not result["waiting"]
    state = web.get("/api/state").json()
    assert not state["refunds"] and not state["approvals"]


def test_model_adapters(web, monkeypatch):
    from unittest.mock import AsyncMock

    msg = "What is the status of order 101?"
    post(web, "demo", 403, task="lookup", engine="hosted", message=msg)
    post(web, "demo", 422, task="ticket", engine="hosted", message=msg, consent=True)
    post(web, "demo", 422, task="lookup", engine="structured", message=msg)
    post(web, "demo", 422, task="chat", engine="scripted", message=msg)
    monkeypatch.setattr(lookup, "openai_key", lambda: "fake")
    for engine, fn in [("local", "decide_local"), ("hosted", "decide")]:
        monkeypatch.setattr(lookup, fn, AsyncMock(return_value=lookup.EXAMPLES[msg]))
        assert "paid" in post(web, "demo", task="lookup", engine=engine, message=msg, consent=True)["message"]
    monkeypatch.setattr(local_chat, "ask", lambda _: "sample")
    assert post(web, "demo", task="chat", engine="local", message=msg)["message"] == "sample"
    monkeypatch.setattr(ticket, "decide_ticket",
                        AsyncMock(return_value=ticket.TicketDecision(name="create_ticket", order_id="101")))
    result = post(web, "demo", task="ticket", engine="local", message="Order 101 is late. Open a ticket.")
    assert result["shop"]["tickets"] == 1
    choice = lookup.OllamaFunction(name="issue_refund", arguments={"order_id": "101", "amount_inr": "100"})
    for engine, fn in [("structured", "structured_decision"), ("local", "native_decision")]:
        monkeypatch.setattr(refund_agent, fn, AsyncMock(return_value=choice))
        result = post(web, "demo", task="refund", engine=engine, message="Refund INR 100 for order 101.")
        assert result["shop"]["refunded_minor"] == 10000


def test_suite_controls(web, monkeypatch):
    from unittest.mock import AsyncMock

    for suite, mode, extra in [
        ("demo", "local", {}), ("heldout", "hosted", {"consent": True}),
        ("refunds", "local", {"trials": 2}), ("safety", "scripted", {"semantic": True}),
        ("heldout", "scripted", {"trials": 2}), ("heldout", "local", {"trials": 0}),
    ]:
        post(web, "benchmark", 422, suite=suite, mode=mode, **extra)
    post(web, "benchmark", 403, suite="fresh", mode="hosted_compare")
    for suite in ("demo", "development", "heldout"):
        post(web, "benchmark", suite=suite, mode="scripted")
        assert web.get("/api/job").json()["state"] == "finished"
    reports = web.get("/api/reports").json()
    assert sorted(r["summary"]["passed"] for r in reports) == [4, 8, 12]
    demo = next(r for r in reports if len(r["rows"]) == 4)
    after = next(row for row in demo["rows"] if row["name"] == "timeout_after")
    assert after["writes"] == [{"status": "timeout", "refunds": 1}, {"status": 200, "refunds": 1}]
    monkeypatch.setattr(lookup, "openai_key", lambda: "fake")
    monkeypatch.setattr(studio, "openai_model", lambda: "fake-model")
    for mode, runner in [("providers", studio.compare_models), ("hosted_compare", studio.compare_refunds)]:
        spy = AsyncMock()
        monkeypatch.setattr(runner, "run", spy)
        post(web, "benchmark", suite="safety", mode=mode, consent=True)
        spy.assert_awaited_once()
        assert "fake-model" in str(spy.await_args)
    trials = AsyncMock()
    monkeypatch.setattr(studio.compare, "main", trials)
    post(web, "benchmark", suite="heldout", mode="compare", trials=3)
    assert trials.await_args.args == ("heldout", 3)


def test_preview_and_saved_views(web, monkeypatch):
    import json

    for suite, count in [("policy", 6), ("demo", 4), ("heldout", 12), ("safety", 12)]:
        response = web.get(f"/api/preview/{suite}").json()
        assert len(response["cases"]) == count
        if suite in {"safety", "heldout"}:
            assert set(response["prompts"]) == {"v1", "v2"}
    assert web.get("/api/preview/bogus").status_code == 422
    monkeypatch.setattr(lookup, "openai_key", lambda: "fake")
    monkeypatch.setattr(studio, "openai_model", lambda: "fake-model")
    cases = studio.conversations.load_conversations()
    examples = {case.message: case.scripted for case in cases}

    async def scripted(message, *args, **kwargs):
        kwargs["on_usage"](10, 4, 0)
        return examples[message]

    monkeypatch.setattr(studio.conversations, "ask_openai", scripted)
    monkeypatch.setattr(studio.conversations, "ask_qwen", scripted)
    post(web, "benchmark", suite="refunds", mode="providers", consent=True)
    reports = web.get("/api/reports").json()
    assert len(reports) == 2
    assert reports[0]["providers"]["openai"]["input_tokens"] == 120
    assert reports[1]["providers"]["qwen"]["passed"] == 12
    assert web.get("/api/job").json()["state"] == "finished"
    path = studio.dashboard.RUNS / reports[0]["id"].split("/")[0] / "models.json"
    path.write_text(json.dumps({}), encoding="utf-8")
    assert "providers" not in web.get("/api/reports").json()[0]
