"""Check the two coverage floors separately using unrounded counts."""

import json
from pathlib import Path


def check(totals: dict) -> int:
    failed = False
    for metric, covered, total, minimum in (
        ("Line", totals["covered_lines"], totals["num_statements"], 85),
        ("Branch", totals["covered_branches"], totals["num_branches"], 80),
    ):
        if total <= 0:
            raise ValueError(f"No {metric.lower()} data in coverage report")
        passed = covered * 100 >= minimum * total
        print(f"{metric} coverage {covered}/{total} ({covered / total:.2%}), "
              f"minimum {minimum}% - {'PASS' if passed else 'FAIL'}")
        failed |= not passed
    return int(failed)


if __name__ == "__main__":
    report = json.loads(Path("coverage.json").read_text(encoding="utf-8"))
    raise SystemExit(check(report["totals"]))
