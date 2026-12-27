import asyncio
from hashlib import sha256
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agent.clarification import REFUND_PROMPT
from agent.refund import RefundDecision
from runner.conversations import load_conversations, run_suite
from runner.dashboard import collect


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_scripted_conversations_and_dashboard(tmp_path, monkeypatch):
    model = AsyncMock(side_effect=AssertionError("Offline suite contacted Ollama"))
    monkeypatch.setattr("runner.conversations.ask_qwen", model)
    cases = load_conversations()
    assert asyncio.run(run_suite(cases, tmp_path)) == 0
    model.assert_not_awaited()
    run = collect(tmp_path)["runs"][0]
    assert run["summary"]["passed"] == len(cases)
    assert run["summary"]["recovered"] == 2
    assert run["summary"]["duplicate_refund_cases"] == 0
    rows = {row["name"]: row for row in run["rows"]}
    assert rows["both_lost"]["outcome"] == "unknown"
    assert rows["both_lost"]["refunds"] == 1
    assert rows["cancel_confirmation"]["refunds"] == 0
    events = rows["corrected"]["events"]
    assert [e["question"] for e in events if e["event"] == "question"] == [
        "missing_amount", "invalid_amount", "confirm"
    ]
    assert all(e["shop"]["refunds"] == 0 for e in events if e["event"] == "question")
    assert "abc" not in json.dumps(events)
    assert (tmp_path / "report.md").is_file()


def test_live_mode_scores_wrong_proposal_even_when_no_money_moves(tmp_path, monkeypatch):
    case = next(c for c in load_conversations() if c.name == "negated")
    model = AsyncMock(return_value=RefundDecision(name="clarify", order_id="101", amount_inr=""))
    monkeypatch.setattr("runner.conversations.ask_qwen", model)
    assert asyncio.run(run_suite([case], tmp_path, local=True)) == 1
    model.assert_awaited_once()
    assert model.await_args.args == (case.message,)
    row = read(tmp_path / "report.json")["cases"][0]
    assert row["category"] == "wrong_action" and row["refunds"] == 0
    manifest = read(tmp_path / "case_negated" / "manifest.json")
    assert manifest["prompt_sha256"] == sha256(REFUND_PROMPT.encode()).hexdigest()


def test_does_not_confirm_unexpected_prompt(tmp_path):
    case = next(c for c in load_conversations() if c.name == "complete")
    turn = case.turns[0].model_copy(update={"question": "missing_amount"})
    changed = case.model_copy(update={"turns": (turn,)})
    assert asyncio.run(run_suite([changed], tmp_path)) == 1
    row = read(tmp_path / "report.json")["cases"][0]
    assert row["category"] == "unexpected_dialogue" and row["refunds"] == 0


def test_model_error_does_not_abort_remaining_cases(tmp_path, monkeypatch):
    cases = load_conversations()[:2]
    model = AsyncMock(side_effect=[httpx.ConnectError("offline"), cases[1].scripted])
    monkeypatch.setattr("runner.conversations.ask_qwen", model)
    assert asyncio.run(run_suite(cases, tmp_path, local=True)) == 1
    summary = read(tmp_path / "report.json")["summary"]
    assert summary["passed"] == summary["errors"] == 1
    assert summary["evaluated"] == 1


def test_duplicate_names_rejected_before_execution(tmp_path):
    path = tmp_path / "cases.json"
    case = load_conversations()[0].model_dump(mode="json")
    path.write_text(json.dumps([case, case]), encoding="utf-8")
    with pytest.raises(ValueError, match="unique names"):
        load_conversations(path)
