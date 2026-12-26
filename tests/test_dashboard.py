import asyncio
import json
import sys
from unittest.mock import Mock

import pytest

from runner import dashboard, demo


def test_dashboard_includes_real_offline_results(tmp_path, monkeypatch):
    folder = tmp_path / "example"
    folder.mkdir()
    monkeypatch.setattr(demo, "new_run", lambda: folder)
    assert asyncio.run(demo.main()) == 0
    monkeypatch.setattr(dashboard, "RUNS", tmp_path)
    monkeypatch.setattr(sys, "argv", ["dashboard", "--no-open"])
    browser = Mock()
    monkeypatch.setattr(dashboard.webbrowser, "open", browser)
    dashboard.main()
    browser.assert_not_called()
    html = (tmp_path / "dashboard.html").read_text(encoding="utf-8")
    assert "<!--RUN_DATA-->" not in html
    report = dashboard.collect(tmp_path)["runs"][0]
    assert report["summary"]["passed"] == 4
    case = next(r for r in report["rows"] if r["name"] == "timeout_after")
    writes = [e for e in case["events"] if e["event"] == "write"]
    assert [w["outcome"] for w in writes] == ["timeout", 200]
    assert all(case["checks"].values())
    assert case["expected"] == "refunded"


def test_embedded_data_cannot_close_script_and_missing_trace_is_allowed(tmp_path):
    report = {"summary": {"passed": 0, "scheduled": 1},
              "cases": [{"name": "empty", "detail": "</script><script>bad()</script>"}]}
    (tmp_path / "report.json").write_text(json.dumps(report))
    (tmp_path / "comparison.json").write_text("{")
    (tmp_path / "trials.json").write_text(json.dumps(report))
    html = dashboard.build(tmp_path).read_text(encoding="utf-8")
    assert "<script>bad()" not in html
    data = dashboard.collect(tmp_path)
    assert data["skipped"] == 2
    assert data["runs"][0]["rows"][0]["events"] == []


def test_no_reports_or_invalid_case_path(tmp_path):
    with pytest.raises(SystemExit, match="runner.demo"):
        dashboard.build(tmp_path)
    with pytest.raises(ValueError, match="scenario name"):
        dashboard.read_case(tmp_path, {"name": "../outside"})
