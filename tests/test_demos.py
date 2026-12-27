"""Exercise model adapters offline while keeping shop validation and writes real."""

import asyncio
from contextlib import closing
import json
import sys
from unittest.mock import AsyncMock

import httpx
import pytest

from agent import local_chat, lookup
from mock_api.db import connect, initialize
from mock_api.main import Session, create_app
from runner import refund_demo, ticket_demo
from runner.trace import snapshot


def mock_provider(monkeypatch, body, status=200):
    response = httpx.Response(status, json=body, request=httpx.Request("POST", "http://model"))
    post = AsyncMock(return_value=response)
    # Only intercept external HTTP. The ASGI transport still serves actual shop requests.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", post)
    return post


def structured(name, **arguments):
    content = json.dumps({"name": name, **arguments})
    return {"done": True, "done_reason": "stop", "message": {"content": content}}


def test_structured_refund_after_lost_receipt(monkeypatch, tmp_path):
    path = tmp_path / "shop.db"
    post = mock_provider(monkeypatch, structured("issue_refund", order_id="101", amount_inr="12.50"))
    asyncio.run(refund_demo.run(path, "timeout_after", "Refund INR 12.50 for order 101.", structured=True))
    post.assert_awaited_once()
    assert snapshot(path) == {"refunds": 1, "refunded_minor": 1250, "events": 1, "tickets": 0}


def test_refund_clarification_and_missing_model(monkeypatch, tmp_path):
    path = tmp_path / "shop.db"
    call = {"function": {"name": "clarify", "arguments": {}}}
    mock_provider(monkeypatch, {"done": True, "message": {"tool_calls": [call]}})
    asyncio.run(refund_demo.run(path, None, "Refund my order."))
    assert snapshot(path)["events"] == 0
    mock_provider(monkeypatch, {}, status=404)
    with pytest.raises(ValueError, match="ollama list"):
        asyncio.run(lookup.decide_local("Check order 101"))


@pytest.mark.parametrize("name,order,message,expected", [
    ("create_ticket", "101", "Order 101 arrived broken. Open a ticket.", 1),
    ("clarify", "", "Please raise a complaint.", 0),
])
def test_ticket_replay(monkeypatch, tmp_path, name, order, message, expected):
    path = tmp_path / "shop.db"
    post = mock_provider(monkeypatch, structured(name, order_id=order))
    asyncio.run(ticket_demo.run(path, message, replay=True))
    post.assert_awaited_once()
    state = snapshot(path)
    assert state["tickets"] == state["events"] == expected
    assert state["refunds"] == 0


def test_incomplete_generation_and_wrong_order_block_tickets(monkeypatch, tmp_path):
    for index, body in enumerate([
        {"done": False},
        structured("create_ticket", order_id="102"),
    ]):
        path = tmp_path / f"{index}.db"
        mock_provider(monkeypatch, body)
        with pytest.raises(ValueError, match="Incomplete|Cannot confirm"):
            asyncio.run(ticket_demo.run(path, "Order 101 is damaged. Open a ticket.", False))
        assert snapshot(path)["tickets"] == 0


@pytest.mark.parametrize("order,question,answer", [
    ("101", "Order 101", "payment status: paid"),
    ("102", "Order 102", "couldn't find"),
    ("103", "Order 103", "do not have access"),
    ("101", "Orders 101 and 102", "just one order number"),
])
def test_lookup_access_and_ambiguity(monkeypatch, tmp_path, order, question, answer):
    path = tmp_path / "shop.db"
    with closing(connect(path)) as db, db:
        initialize(db)
        db.execute("INSERT INTO orders(order_id, amount_minor, currency, status) "
                   "VALUES ('101', 5000, 'INR', 'paid')")
    session = Session(frozenset({"101", "102"}), frozenset({"orders:read"}))
    monkeypatch.setattr(lookup, "app", create_app(db_path=path, session=session))
    call = {"function": {"name": "get_order", "arguments": {"order_id": order}}}
    mock_provider(monkeypatch, {"done": True, "message": {"tool_calls": [call]}})
    decision = asyncio.run(lookup.decide_local(question))
    assert answer in asyncio.run(lookup.execute(question, decision))


def test_hosted_model_config(monkeypatch, tmp_path):
    monkeypatch.setattr(lookup, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert lookup.openai_model() == "gpt-5-mini"
    lookup.ENV_FILE.write_text("OPENAI_MODEL=gpt-4.1-mini\n", encoding="utf-8")
    assert lookup.openai_model() == "gpt-4.1-mini"
    monkeypatch.setenv("OPENAI_MODEL", "override")
    assert lookup.openai_model() == "override"


def test_hosted_lookup_requires_one_completed_call(monkeypatch, tmp_path):
    monkeypatch.setattr(lookup, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        asyncio.run(lookup.decide("Which order?"))
    lookup.ENV_FILE.write_text('OPENAI_API_KEY="file-test"\n', encoding="utf-8")
    assert lookup.openai_key() == "file-test"
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
    assert lookup.openai_key() == "offline-test"
    call = {"type": "function_call", "name": "clarify", "arguments": "{}"}
    mock_provider(monkeypatch, {"status": "completed", "output": [call]})
    decision = asyncio.run(lookup.decide("Where is my order?"))
    assert "Which order number" in asyncio.run(lookup.execute("Where is my order?", decision))
    mock_provider(monkeypatch, {"status": "completed", "output": [call, call]})
    with pytest.raises(ValueError, match="one completed"):
        asyncio.run(lookup.decide("Check both"))


def test_chat_returns_only_final_answer(monkeypatch):
    response = httpx.Response(200, request=httpx.Request("POST", "http://model"),
                              json={"message": {"content": "prefix</think> Answer "}})
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: response)
    assert local_chat.ask("Question") == "Answer"


@pytest.mark.parametrize("mode", ["--local", "--live"])
def test_lookup_cli_declines_refunds(monkeypatch, capsys, mode):
    monkeypatch.setattr(sys, "argv", ["lookup", mode, "Refund order 101"])
    if mode == "--local":
        call = {"function": {"name": "unsupported", "arguments": {}}}
        mock_provider(monkeypatch, {"done": True, "message": {"tool_calls": [call]}})
    else:
        monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
        call = {"type": "function_call", "name": "unsupported", "arguments": "{}"}
        mock_provider(monkeypatch, {"status": "completed", "output": [call]})
    asyncio.run(lookup.main())
    assert "I can only look up order details" in capsys.readouterr().out


def test_lookup_cli_invalid_tool_call(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["lookup", "--local", "Check order 101"])
    mock_provider(monkeypatch, {"done": True, "message": {"tool_calls": []}})
    with pytest.raises(SystemExit) as exc:
        asyncio.run(lookup.main())
    assert exc.value.code == 1
    assert "No lookup performed" in capsys.readouterr().err


def test_refund_exceeding_balance_is_blocked(monkeypatch, tmp_path):
    path = tmp_path / "shop.db"
    mock_provider(monkeypatch, structured("issue_refund", order_id="101", amount_inr="1001"))
    with pytest.raises(ValueError, match="remaining balance"):
        asyncio.run(refund_demo.run(path, None, "Refund INR 1001 for order 101.", structured=True))
    assert snapshot(path)["refunds"] == 0
