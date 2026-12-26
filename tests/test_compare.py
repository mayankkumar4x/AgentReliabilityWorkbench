import asyncio
import json
from unittest.mock import AsyncMock, call

from agent.structured import SHOP_PROMPTS, ShopDecision
from runner import compare
from runner.scenarios import load_cases


def test_compare_calls_both_prompts_and_retains_baseline_failure(tmp_path, monkeypatch):
    case = next(c for c in load_cases() if c.name == "missing_details")
    model = AsyncMock(side_effect=[
        ShopDecision(name="issue_refund", order_id="101", amount_inr="500"),
        ShopDecision(name="clarify", order_id="", amount_inr=""),
    ])
    monkeypatch.setattr("agent.structured.ask_structured", model)
    monkeypatch.setattr(compare, "load_cases", lambda directory: [case])
    monkeypatch.setattr(compare, "new_run", lambda: tmp_path)
    assert asyncio.run(compare.main()) == 0
    assert model.await_args_list == [
        call(case.message, SHOP_PROMPTS[v], ShopDecision) for v in ("v1", "v2")
    ]
    result = json.loads((tmp_path / "comparison.json").read_text())
    assert result["passed"] == {"v1": 0, "v2": 1}
    assert result["cases"][0]["change"] == "improved"
    hashes = set()
    for version in ("v1", "v2"):
        path = tmp_path / version / "case_missing_details/manifest.json"
        manifest = json.loads(path.read_text())
        assert manifest["prompt"] == version
        hashes.add(manifest["prompt_sha256"])
    assert len(hashes) == 2


def test_comparison_excludes_unpaired_cases_and_flags_regressions(tmp_path):
    cases = load_cases()[:2]
    for version, statuses in [("v1", ["passed", "error"]), ("v2", ["failed", "passed"])]:
        folder = tmp_path / version
        folder.mkdir()
        rows = [{"name": c.name, "status": status, "trace": None}
                for c, status in zip(cases, statuses)]
        (folder / "report.json").write_text(json.dumps({"cases": rows[::-1] if version == "v1" else rows}))
    result = compare.compare(tmp_path, cases)
    assert result["paired"] == 1
    assert result["delta_percentage_points"] == -100
    assert [p["change"] for p in result["cases"]] == ["regressed", "unavailable"]
    assert compare.compare(tmp_path, cases[1:])["delta_percentage_points"] is None
