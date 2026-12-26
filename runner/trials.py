"""Summarize fresh local calls separately from retries of a shop operation."""

from argparse import ArgumentTypeError
from collections import Counter
import json
from pathlib import Path

from agent.structured import MODEL
from runner.report import format_counts, rate
from runner.scenarios import Scenario


def trial_count(value: str) -> int:
    count = int(value)
    if count < 1:
        raise ArgumentTypeError("Trial count must be positive")
    return count


def write_trials(root: Path, folders: list[Path], cases: list[Scenario], prompt: str):
    reports = []
    links = []
    for folder in folders:
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        reports.append({row["name"]: row for row in report["cases"]})
        relative = folder.relative_to(root).as_posix()
        links.append(f"[{relative}]({relative}/report.md)")

    rows = []
    totals = Counter()
    categories = Counter()
    for case in cases:
        runs = [report[case.name] for report in reports]
        counts = Counter(row["status"] for row in runs)
        totals.update(counts)
        evaluated = counts["passed"] + counts["failed"]
        tools = Counter(row["proposal"] for row in runs if row.get("proposal"))
        failures = Counter(row["category"] for row in runs if row.get("category"))
        categories.update(failures)
        complete = evaluated == len(runs)
        rows.append({
            "name": case.name, "passed": counts["passed"], "evaluated": evaluated,
            "errors": counts["error"], "incomplete": counts["incomplete"],
            "all_passed": counts["passed"] == len(runs) if complete else None,
            "proposals": dict(tools),
            "failure_categories": dict(failures),
            "same_action": len(tools) == 1 if complete and tools.total() == len(runs) else None,
        })
    summary = {
        "model": MODEL, "prompt": prompt, "split": cases[0].split, "trials": len(folders),
        "scheduled": len(folders) * len(cases), "passed": totals["passed"],
        "evaluated": totals["passed"] + totals["failed"],
        "errors": totals["error"], "incomplete": totals["incomplete"],
        "failure_categories": dict(categories),
    }
    for key in ("all_passed", "same_action"):
        available = [row[key] for row in rows if row[key] is not None]
        summary[key] = {"count": sum(available), "available": len(available)}

    def metric(key):
        return rate(summary[key]["count"], summary[key]["available"])

    lines = [
        f"# {MODEL} · {prompt} · {summary['split']}", "",
        f"{len(folders)} trials per case. {summary['scheduled']} scheduled calls, "
        f"{totals['error']} execution errors, {totals['incomplete']} incomplete results.", "",
        f"- Passed trials — {rate(summary['passed'], summary['evaluated'])}",
        f"- Primary failures — {format_counts(categories)}",
        f"- Cases passing every trial — {metric('all_passed')}",
        f"- Cases with the same proposed action every time — {metric('same_action')}", "",
        "Action consistency compares tool names only. A repeated mistake counts as consistent. "
        "Case rates require complete trials and action consistency also requires a proposal each time.", "",
        "| Case | Passed / evaluated | Errors or incomplete | Proposed actions | Primary failures |",
        "| --- | ---: | ---: | --- | --- |",
    ]
    for row in rows:
        actions = ", ".join(f"{k} × {v}" for k, v in row["proposals"].items())
        lines.append(f"| {row['name']} | {rate(row['passed'], row['evaluated'])} | "
                     f"{row['errors'] + row['incomplete']} | {actions or 'N/A'} | "
                     f"{format_counts(row['failure_categories'])} |")
    lines.extend(["", "## Individual reports", "", " · ".join(links), ""])
    (root / "trials.md").write_text("\n".join(lines), encoding="utf-8")
    (root / "trials.json").write_text(
        json.dumps({"summary": summary, "cases": rows}, indent=2) + "\n", encoding="utf-8")
    print(f"Repeated trials: {root / 'trials.md'}")
    return summary
