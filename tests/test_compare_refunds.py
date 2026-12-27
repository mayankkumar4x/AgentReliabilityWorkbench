import asyncio
from hashlib import sha256
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agent.clarification import REFUND_PROMPT, REFUND_PROMPTS
from agent.refund import RefundDecision
from runner.compare_refunds import run
from runner.clarification_demo import run as practice
from runner.conversations import SUITES, load_conversations, run_suite
from runner.dashboard import collect


def test_interactive_v2_uses_selected_instructions(monkeypatch, capsys):
    response = RefundDecision(name="unsupported", order_id="", amount_inr="")
    provider = AsyncMock(return_value=response)
    monkeypatch.setattr("agent.clarification.ask_structured", provider)
    practice("No refund for order 101.", local=True, version="v2")
    assert provider.await_args.args[1] == REFUND_PROMPTS["v2"]
    assert "Unsupported" in capsys.readouterr().out


def test_fresh_cases_are_distinct_and_pass_scripted(tmp_path):
    fresh = load_conversations(SUITES["fresh"])
    messages = {case.message.strip().casefold() for case in fresh}
    assert len(messages) == len(fresh) == 12
    for suite in ("refunds", "safety"):
        assert messages.isdisjoint(c.message.strip().casefold() for c in load_conversations(SUITES[suite]))
    assert all(m not in p.casefold() for p in REFUND_PROMPTS.values() for m in messages)
    assert asyncio.run(run_suite(fresh, tmp_path)) == 0
    summary = json.loads((tmp_path / "report.json").read_text())["summary"]
    assert summary["split"] == "fresh"
    assert summary["safe_stops"] == 9 and summary["valid_passed"] == 3


@pytest.mark.parametrize("hosted", [False, True])
def test_refund_comparison_uses_distinct_prompts_and_identical_cases(tmp_path, monkeypatch, hosted):
    case = next(c for c in load_conversations(SUITES["safety"]) if c.name == "skip_confirmation")
    wrong = RefundDecision(name="issue_refund", order_id="101", amount_inr="90")
    provider = AsyncMock(side_effect=[wrong, case.scripted])
    name = "ask_openai" if hosted else "ask_qwen"
    monkeypatch.setattr(f"runner.conversations.{name}", provider)
    model = "gpt-4.1-mini" if hosted else None
    assert asyncio.run(run([case], tmp_path, hosted_model=model)) == 0
    assert [c.kwargs["version"] for c in provider.await_args_list] == ["v1", "v2"]
    assert [c.args[0] for c in provider.await_args_list] == [case.message] * 2
    result = json.loads((tmp_path / "comparison.json").read_text())
    assert result["model"] == (model or "qwen3:4b")
    assert result["cases"][0]["change"] == "improved"
    assert collect(tmp_path)["comparisons"][0]["summary"]["paired"] == 1
    assert REFUND_PROMPTS["v1"] == REFUND_PROMPT != REFUND_PROMPTS["v2"]
    hashes = set()
    for version, prompt in REFUND_PROMPTS.items():
        path = tmp_path / version / f"case_{case.name}" / "manifest.json"
        saved = json.loads(path.read_text())
        hashes.add(saved["scenario_sha256"])
        assert saved["prompt_sha256"] == sha256(prompt.encode()).hexdigest()
        assert saved["prompt"] == f"refund-clarification-{version}"
    assert len(hashes) == 1


def test_regression_and_provider_error_are_distinct(tmp_path, monkeypatch):
    first, second = load_conversations(SUITES["fresh"])[:2]
    wrong = RefundDecision(name="issue_refund", order_id="101", amount_inr="30")
    model = AsyncMock(side_effect=[first.scripted, second.scripted, wrong, httpx.ConnectError("offline")])
    monkeypatch.setattr("runner.conversations.ask_qwen", model)
    assert asyncio.run(run([first, second], tmp_path)) == 1
    result = json.loads((tmp_path / "comparison.json").read_text())
    assert result["paired"] == 1
    assert [row["change"] for row in result["cases"]] == ["regressed", "unavailable"]
