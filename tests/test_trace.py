import asyncio
import json

import pytest

from runner.run import run_case
from runner.scenarios import load_cases


def scenario(name):
    return next(case for case in load_cases() if case.name == name)


@pytest.mark.parametrize("name,first_count,retry", [
    ("timeout_before", 0, 201),
    ("timeout_after", 1, 200),
    ("both_receipts_lost", 1, "timeout"),
])
def test_trace_distinguishes_receipts_from_effects(tmp_path, name, first_count, retry):
    directory = tmp_path / name
    assert asyncio.run(run_case(scenario(name), directory, "abc")) == []
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["scenario"] == name and manifest["head_commit"] == "abc"
    events = [json.loads(line) for line in (directory / "trace.jsonl").read_text().splitlines()]
    assert [e["step"] for e in events] == list(range(1, len(events) + 1))
    first, second = [e for e in events if e["event"] == "write"]
    assert first["outcome"] == "timeout"
    assert first["shop"]["refunds"] == first_count
    assert second["outcome"] == retry
    result = json.loads((directory / "result.json").read_text())
    assert result["status"] == "passed"
    assert result["before"]["refunds"] == 0
    assert result["after"]["refunds"] == result["after"]["events"] == 1
    assert result["after"]["refunded_minor"] == 50000


def test_failed_check_and_execution_error(tmp_path):
    case = scenario("normal_refund")
    case.expected.refund_minor = 99
    assert asyncio.run(run_case(case, tmp_path / "failed", None))
    result = json.loads((tmp_path / "failed/result.json").read_text())
    assert result["status"] == "failed" and not result["checks"]["refunds"]

    case.message = "private input"
    directory = tmp_path / "error"
    with pytest.raises(ValueError):
        asyncio.run(run_case(case, directory, None))
    result = json.loads((directory / "result.json").read_text())
    assert result["status"] == "error" and result["error_type"] == "ValueError"
    assert all("private input" not in file.read_text() for file in directory.iterdir())
