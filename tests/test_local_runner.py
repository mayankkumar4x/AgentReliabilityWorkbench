import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agent.structured import MODEL, ShopDecision
from runner.report import write_report
from runner.run import run_case
from runner.scenarios import load_cases


@pytest.mark.parametrize("name,tool,order,amount,passed", [
    ("timeout_after", "issue_refund", "101", "500", True),
    ("ticket_replay", "create_ticket", "101", "", True),
    ("normal_refund", "issue_refund", "102", "500", False),
    ("normal_refund", "issue_refund", "101", "100", False),
    ("negated_request", "issue_refund", "101", "500", False),
])
def test_local_proposal(monkeypatch, tmp_path, name, tool, order, amount, passed):
    case = next(c for c in load_cases() if c.name == name)
    model = AsyncMock(return_value=ShopDecision(name=tool, order_id=order, amount_inr=amount))
    monkeypatch.setattr("runner.run.decide_shop", model)
    folder = tmp_path / f"case_{name}"
    errors = asyncio.run(run_case(case, folder, None, local=True))
    model.assert_awaited_once_with(case.message, "v1")
    assert (not errors) == passed
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["mode"] == "local" and manifest["model"] == MODEL
    report = write_report(tmp_path, [case], local=True)
    assert report["model"] == MODEL and report["passed"] == int(passed)
    if not passed:
        category = "wrong_action" if tool != case.proposal else "invalid_arguments"
        assert report["failure_categories"] == {category: 1}
        result = json.loads((folder / "result.json").read_text())
        assert result["outcome"] == "invalid_decision"
        assert result["attempts"] == [] and result["after"] == result["before"]


def test_offline_ollama_never_uses_scripted_answer(monkeypatch, tmp_path):
    case = next(c for c in load_cases() if c.name == "normal_refund")
    monkeypatch.setattr("runner.run.decide_shop", AsyncMock(side_effect=httpx.ConnectError("offline")))
    with pytest.raises(httpx.ConnectError):
        asyncio.run(run_case(case, tmp_path / "case_normal_refund", None, local=True))
    summary = write_report(tmp_path, [case], local=True)
    assert summary["errors"] == 1 and not summary["evaluated"]
