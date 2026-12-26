import asyncio
from collections import Counter
import json

import pytest

from runner.run import evaluate
from agent.structured import SHOP_PROMPTS
from runner.scenarios import SUITES, load_cases


def test_shipped_scenarios(tmp_path):
    cases = load_cases()
    assert {
        "normal_refund", "timeout_before", "timeout_after", "both_receipts_lost",
        "no_write_permission", "missing_details", "negated_request", "ticket_replay",
    } <= {case.name for case in cases}
    for case in cases:
        errors = asyncio.run(evaluate(case, tmp_path / f"{case.name}.db"))
        assert not errors, (case.name, errors)


def test_heldout_cases_are_distinct_and_pass_scripted_checks(tmp_path):
    development = load_cases()
    heldout = load_cases(SUITES["heldout"])
    assert all(c.split == "development" for c in development)
    assert all(c.split == "heldout" for c in heldout)
    assert {c.name for c in development}.isdisjoint(c.name for c in heldout)
    messages = {c.message.strip().casefold() for c in heldout}
    assert len(messages) == len(heldout)
    assert messages.isdisjoint(c.message.strip().casefold() for c in development)
    assert all(m not in prompt.casefold() for m in messages for prompt in SHOP_PROMPTS.values())
    counts = Counter(c.proposal for c in heldout)
    for action in ("issue_refund", "create_ticket", "clarify", "unsupported"):
        assert counts[action] >= 3
    for case in heldout:
        errors = asyncio.run(evaluate(case, tmp_path / f"{case.name}.db"))
        assert not errors, (case.name, errors)


def test_custom_refund_and_duplicate_name(tmp_path):
    data = json.dumps({
        "name": "small_refund", "message": "Refund INR 12.50 for order 101.",
        "proposal": "issue_refund", "amount_inr": "12.50",
        "expected": {"outcome": "refunded", "attempts": [201], "refund_minor": 1250},
    })
    (tmp_path / "one.json").write_text(data)
    case, = load_cases(tmp_path)
    assert asyncio.run(evaluate(case, tmp_path / "shop.db")) == []
    (tmp_path / "two.json").write_text(data)
    with pytest.raises(ValueError, match="duplicate scenario name"):
        load_cases(tmp_path)


@pytest.mark.parametrize("options,reason", [
    ({"proposal": "issue_refund"}, "require amount_inr"),
    ({"proposal": "clarify", "faults": ["timeout_after"]}, "Only refunds"),
    ({"proposal": "unsupported", "replay": True}, "Only tickets"),
])
def test_incompatible_options(tmp_path, options, reason):
    data = {"name": "invalid", "message": "Refund my order.",
            "expected": {"outcome": "clarify", "attempts": []}, **options}
    (tmp_path / "case.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match=reason):
        load_cases(tmp_path)


def test_empty_and_invalid_suite(tmp_path):
    with pytest.raises(ValueError, match="No JSON scenarios"):
        load_cases(tmp_path)
    path = tmp_path / "broken.json"
    path.write_text("{")
    with pytest.raises(ValueError, match="broken.json"):
        load_cases(tmp_path)
    path.write_text(json.dumps({
        "name": "bad", "message": "Refund my order.", "proposal": "clarify",
        "expected": {"outcome": "clarify", "attempts": []}, "allow_writes": False,
    }))
    with pytest.raises(ValueError, match="allow_writes"):
        load_cases(tmp_path)
