import argparse
import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agent.structured import ShopDecision
from runner import compare, run
from runner.scenarios import load_cases
from runner.trials import trial_count


def decision(name):
    return ShopDecision(name=name, order_id="", amount_inr="")


def test_repeated_comparison(monkeypatch, tmp_path):
    case = next(c for c in load_cases() if c.name == "missing_details")
    model = AsyncMock(side_effect=[decision(name) for name in
                                  ("unsupported", "unsupported", "clarify", "unsupported")])
    monkeypatch.setattr(run, "decide_shop", model)
    monkeypatch.setattr(compare, "load_cases", lambda directory: [case])
    monkeypatch.setattr(compare, "new_run", lambda: tmp_path)
    assert asyncio.run(compare.main(trials=2)) == 1
    assert model.await_count == 4
    result = json.loads((tmp_path / "comparison.json").read_text())
    assert result["paired"] == 2
    assert result["passed"] == {"v1": 0, "v2": 1}
    assert [row["trial"] for row in result["cases"]] == [1, 2]
    for pair in result["cases"]:
        for version in ("v1", "v2"):
            assert (tmp_path / version / pair[version]["trace"]).is_file()
    v1 = json.loads((tmp_path / "v1/trials.json").read_text())["summary"]
    assert v1["same_action"]["count"] == 1 and v1["all_passed"]["count"] == 0
    assert v1["failure_categories"] == {"wrong_action": 2}
    v2 = json.loads((tmp_path / "v2/trials.json").read_text())["summary"]
    assert v2["same_action"]["count"] == 0 and v2["passed"] == 1


def test_outage_excluded_from_consistency(monkeypatch, tmp_path):
    case = next(c for c in load_cases() if c.name == "missing_details")
    model = AsyncMock(side_effect=[httpx.ConnectError("offline"), decision("clarify")])
    monkeypatch.setattr(run, "decide_shop", model)
    assert asyncio.run(run.run_trials([case], tmp_path, None, local=True, prompt="v2", trials=2)) == 1
    summary = json.loads((tmp_path / "trials.json").read_text())["summary"]
    assert summary["scheduled"] == 2
    assert summary["evaluated"] == summary["passed"] == summary["errors"] == 1
    assert summary["all_passed"]["available"] == summary["same_action"]["available"] == 0


def test_trial_count():
    assert trial_count("3") == 3
    with pytest.raises(argparse.ArgumentTypeError):
        trial_count("0")
