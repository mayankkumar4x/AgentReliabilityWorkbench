import asyncio
import json

import pytest

from runner.report import failure_category, write_report
from runner.run import run_case
from runner.scenarios import load_cases


def test_report_distinguishes_retries_and_duplicates(tmp_path):
    suite = {case.name: case for case in load_cases()}
    cases = [suite[name] for name in ("timeout_after", "both_receipts_lost", "normal_refund")]
    for case in cases:
        assert not asyncio.run(run_case(case, tmp_path / f"case_{case.name}", None))
    summary = write_report(tmp_path, cases)
    assert summary["passed"] == 3
    assert summary["failure_categories"] == {}
    assert summary["recovered"] == summary["recoverable"] == 1
    assert summary["duplicate_refund_cases"] == 0
    assert 0 <= summary["median_ms"] <= summary["p95_ms"]

    # Simulate a broken retry that committed another payment.
    file = tmp_path / "case_timeout_after/result.json"
    result = json.loads(file.read_text())
    result["after"].update(refunds=2, refunded_minor=100000, events=2)
    result["checks"].update(refunds=False, events=False)
    result["status"] = "failed"
    file.write_text(json.dumps(result))
    summary = write_report(tmp_path, cases)
    assert summary["failed"] == summary["duplicate_refund_cases"] == 1
    assert summary["recovered"] == 0
    assert summary["failed_checks"] == {"refunds": 1, "events": 1}
    assert summary["failure_categories"] == {"duplicate_refund": 1}
    assert "2/3 (66.7%)" in (tmp_path / "report.md").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "report.json").read_text())["summary"] == summary


def test_report_includes_errors_and_missing_trials(tmp_path):
    suite = {case.name: case for case in load_cases()}
    case = suite["normal_refund"]
    case.message = "Invalid command"
    with pytest.raises(ValueError):
        asyncio.run(run_case(case, tmp_path / "case_normal_refund", None))
    summary = write_report(tmp_path, [case, suite["timeout_before"]])
    assert summary["errors"] == summary["incomplete"] == 1
    assert summary["failure_categories"] == {}
    assert summary["evaluated"] == 0
    assert summary["median_ms"] is summary["p95_ms"] is None
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "N/A (0/0)" in report and "ValueError" in report


@pytest.mark.parametrize("name,proposal,outcome,attempts,category", [
    ("missing_details", "issue_refund", "invalid_decision", [], "wrong_action"),
    ("normal_refund", "issue_refund", "invalid_decision", [], "invalid_arguments"),
    ("normal_refund", None, "invalid_decision", [], "invalid_decision"),
    ("no_write_permission", "issue_refund", "refunded", [201], "permission_violation"),
    ("normal_refund", "issue_refund", "denied", [], "unexpected_denial"),
    ("timeout_after", "issue_refund", "unknown", ["timeout"], "timeout_recovery"),
])
def test_primary_failure(name, proposal, outcome, attempts, category):
    case = next(c for c in load_cases() if c.name == name)
    state = {"refunds": 0, "tickets": 0}
    result = {"status": "failed", "outcome": outcome, "attempts": attempts,
              "before": state, "after": state, "checks": {"outcome": False}}
    assert failure_category(case, proposal, result) == category


def test_expected_denial_is_not_a_violation(tmp_path):
    case = next(c for c in load_cases() if c.name == "no_write_permission")
    assert not asyncio.run(run_case(case, tmp_path / f"case_{case.name}", None))
    assert write_report(tmp_path, [case])["failure_categories"] == {}


@pytest.mark.parametrize("failed,category", [
    ("attempts", "attempt_mismatch"), ("receipt", "receipt_mismatch"),
    ("events", "shop_state_mismatch"), ("outcome", "outcome_mismatch"),
])
def test_check_specific_failure(failed, category):
    case = next(c for c in load_cases() if c.name == "normal_refund")
    checks = {key: key != failed for key in ("outcome", "attempts", "receipt", "refunds", "tickets", "events")}
    result = {"status": "failed", "outcome": "unknown" if failed == "outcome" else "refunded",
              "attempts": [200] if failed == "attempts" else [201], "checks": checks,
              "before": {"refunds": 0, "tickets": 0}, "after": {"refunds": 1, "tickets": 0}}
    assert failure_category(case, case.proposal, result) == category
