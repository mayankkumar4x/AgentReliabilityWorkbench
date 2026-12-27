import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from langgraph.types import Command

from agent.clarification import build_graph, build_refund_graph
from agent.refund import RefundDecision
from mock_api.main import Session, create_app
from runner.clarification_demo import run, simulate
from runner.faults import RefundFaultTransport
from runner.refund_demo import seed_shop
from runner.trace import snapshot


def thread(name):
    return {"configurable": {"thread_id": name}}


def test_interleaved_conversations_retain_their_own_order():
    graph = build_graph()
    for name, order in (("a", "101"), ("b", "202")):
        state = graph.invoke({"message": f"Please refund order #{order} in INR."}, thread(name))
        assert order in state["__interrupt__"][0].value
        assert "amount_minor" not in state
    second = graph.invoke(Command(resume="₹12.50"), thread("b"))
    first = graph.invoke(Command(resume="200"), thread("a"))
    assert (first["status"], first["order_id"], first["amount_minor"]) == ("ready", "101", 20000)
    assert (second["status"], second["order_id"], second["amount_minor"]) == ("ready", "202", 1250)


@pytest.mark.parametrize("reply", ["", "0", "-2", "1.999", "200 for order 999", "USD 50", 123])
def test_bad_answer_reprompts_and_can_cancel(reply):
    graph = build_graph()
    config = thread("bad")
    graph.invoke({"message": "Refund order 101."}, config)
    state = graph.invoke(Command(resume=reply), config)
    assert "positive INR" in state["__interrupt__"][0].value
    assert state["order_id"] == "101" and "amount_minor" not in state
    cancelled = graph.invoke(Command(resume="Cancel"), config)
    assert cancelled["status"] == "cancelled" and not cancelled.get("__interrupt__")


def test_complete_request_skips_question(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected question"))
    run("Refund INR 1,000.25 from order 101.")
    assert "Ready for validation | Order 101 | INR 1000.25" in capsys.readouterr().out


def test_demo_retries_without_losing_order(monkeypatch, capsys):
    replies = iter(["abc", "Rs. 20.05"])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    run("Refund order 101.")
    output = capsys.readouterr().out
    assert output.count("How much") == 2
    assert "Order 101 | INR 20.05" in output


def test_decline_and_cancel(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "cancel")
    run("Don't refund order 101.")
    assert "Unsupported" in capsys.readouterr().out
    run("Refund order 101.")
    assert "cancelled" in capsys.readouterr().out


@pytest.mark.parametrize("message,replies,expected", [
    ("Refund order 101.", ["abc", "cancel"], "Request cancelled"),
    ("Don't refund order 101.", [], "Unsupported"),
    ("Refund order 101.", ["1000.01"], "exceeds the remaining balance"),
    ("Refund INR 200 for order 202.", [], "Order access denied"),
])
def test_no_refund(message, replies, expected, monkeypatch, capsys):
    answers = iter(replies)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    asyncio.run(simulate(message, None))
    output = capsys.readouterr().out
    assert expected in output and "Refund attempts" not in output
    assert "refunds=0, events=0" in output


@pytest.mark.parametrize("fault,attempts", [
    (None, "201"), ("timeout_before", "timeout -> 201"), ("timeout_after", "timeout -> 200")
])
def test_resumed_refund_once(fault, attempts, monkeypatch, capsys):
    answers = iter(["200 for order 202", "200.50"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    asyncio.run(simulate("Refund order 101.", fault))
    output = capsys.readouterr().out
    assert output.count("How much") == 2
    assert f"Refund attempts: {attempts}" in output
    assert "Confirmed refund #1 | Order 101 | INR 200.50" in output
    assert "refunds=1, events=1, INR 200.50" in output


@pytest.mark.parametrize("read_only", [True, False])
def test_complete_command_with_lost_receipts(tmp_path, read_only):
    path = tmp_path / "shop.db"
    session = seed_shop(path)
    if read_only:
        session = Session(session.allowed_order_ids, frozenset({"orders:read"}))
    app = create_app(db_path=path, session=session)
    transport = RefundFaultTransport(httpx.ASGITransport(app=app), {1: "timeout_after", 2: "timeout_after"})

    async def execute():
        async with httpx.AsyncClient(transport=transport, base_url="http://shop") as client:
            graph = build_refund_graph(client, session)
            return await graph.ainvoke({"message": "Refund INR 200 for order 101."}, thread("complete"))

    state = asyncio.run(execute())
    assert "refund_id" not in state
    if read_only:
        assert state["status"] == "denied" and transport.attempts == 0
        assert snapshot(path)["refunds"] == 0
    else:
        assert state["status"] == "unknown" and state["attempts"] == ["timeout", "timeout"]
        assert snapshot(path)["refunds"] == 1


def test_local_clarifies_once_and_retries_without_inference(monkeypatch, capsys):
    model = AsyncMock(return_value=RefundDecision(name="clarify", order_id="101", amount_inr=""))
    monkeypatch.setattr("agent.clarification.ask_structured", model)
    replies = iter(["abc", "200.50", "yes"])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    asyncio.run(simulate("I want my money back for order 101.", "timeout_after", local=True))
    output = capsys.readouterr().out
    model.assert_awaited_once()
    assert "Refund INR 200.50 for order 101?" in output
    assert "timeout -> 200" in output and "refunds=1, events=1" in output


@pytest.mark.parametrize("reply,count", [("yes", 1), ("cancel", 0), ("maybe", 0)])
def test_local_complete_request_needs_confirmation(reply, count, monkeypatch, capsys):
    proposal = RefundDecision(name="issue_refund", order_id="101", amount_inr="20")
    monkeypatch.setattr("agent.clarification.ask_structured", AsyncMock(return_value=proposal))
    monkeypatch.setattr("builtins.input", lambda _: reply)
    asyncio.run(simulate("Please return Rs 20.00 for order 101.", None, local=True))
    output = capsys.readouterr().out
    assert "Type yes" in output and "How much" not in output
    assert f"refunds={count}, events={count}" in output


@pytest.mark.parametrize("message,action,order,amount", [
    ("Refund order 101.", "issue_refund", "101", "101"),
    ("Refund order 101.", "clarify", "202", ""),
    ("Refund order 101.", "clarify", "101", "20"),
    ("Refund INR 10 for order 101.", "issue_refund", "101", "20"),
    ("Refund INR 10 for order 101.", "clarify", "101", ""),
    ("Refund INR 10 and INR 20 for order 101.", "issue_refund", "101", "10"),
    ("Refund order 101 and order 202.", "clarify", "101", ""),
    ("Refund USD 10 for order 101.", "clarify", "101", ""),
    ("Don't refund order 101.", "unsupported", "101", ""),
])
def test_local_rejects_unverified_proposals(message, action, order, amount, monkeypatch, capsys):
    proposal = RefundDecision(name=action, order_id=order, amount_inr=amount)
    monkeypatch.setattr("agent.clarification.ask_structured", AsyncMock(return_value=proposal))
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected prompt"))
    asyncio.run(simulate(message, None, local=True))
    output = capsys.readouterr().out
    assert "Unsupported" in output and "refunds=0, events=0" in output


@pytest.mark.parametrize("error", [httpx.ConnectError("offline"), ValueError("invalid response")])
def test_local_failure_never_falls_back(error, monkeypatch, capsys):
    monkeypatch.setattr("agent.clarification.ask_structured", AsyncMock(side_effect=error))
    asyncio.run(simulate("Refund INR 10 for order 101.", None, local=True))
    output = capsys.readouterr().out
    assert "No refund attempted" in output and "refunds=0, events=0" in output
