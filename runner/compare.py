"""Compare two local prompts on the same loaded cases and retry policy."""

import argparse
import asyncio
import json
from pathlib import Path

from agent.structured import MODEL
from runner.report import rate
from runner.run import run_trials
from runner.scenarios import SUITES, load_cases
from runner.trace import current_commit, new_run
from runner.trials import trial_count


def trial_pairs(directory: Path, cases, trial: int, suffix: Path) -> list[dict]:
    reports = {}
    for version in ("v1", "v2"):
        report = json.loads((directory / version / suffix / "report.json").read_text(encoding="utf-8"))
        for row in report["cases"]:
            if row["trace"]:
                row["trace"] = (suffix / row["trace"]).as_posix()
        reports[version] = {row["name"]: row for row in report["cases"]}

    pairs = []
    for case in cases:
        left, right = (reports[v][case.name] for v in ("v1", "v2"))
        verdicts = left["status"], right["status"]
        if not set(verdicts) <= {"passed", "failed"}:
            change = "unavailable"
        elif verdicts[0] == verdicts[1]:
            change = "unchanged"
        else:
            change = "improved" if verdicts[1] == "passed" else "regressed"
        pairs.append({"name": case.name, "trial": trial, "change": change, "v1": left, "v2": right})
    return pairs


def compare(directory: Path, cases, trials=1, *, model=MODEL) -> dict:
    pairs = []
    for trial in range(1, trials + 1):
        suffix = Path(f"trial_{trial:03d}") if trials > 1 else Path()
        pairs.extend(trial_pairs(directory, cases, trial, suffix))
    scored = [p for p in pairs if p["change"] != "unavailable"]
    counts = {v: sum(p[v]["status"] == "passed" for p in scored) for v in ("v1", "v2")}
    delta = 100 * (counts["v2"] - counts["v1"]) / len(scored) if scored else None
    result = {"model": model, "split": cases[0].split, "paired": len(scored), "scheduled": len(pairs),
              "trials": trials,
              "distinct_messages": len({c.message for c in cases}), "passed": counts,
              "delta_percentage_points": delta, "cases": pairs}
    change_text = f"{delta:+.1f} percentage points" if scored else "N/A"
    report_name = "trials.md" if trials > 1 else "report.md"
    lines = [
        f"# Prompt comparison for {model} ({cases[0].split})", "",
        f"Paired results for {len(scored)}/{len(pairs)} scheduled pairs. "
        f"The suite contains {result['distinct_messages']} distinct messages.", "",
        f"- [V1](v1/{report_name}) — {rate(counts['v1'], len(scored))}",
        f"- [V2](v2/{report_name}) — {rate(counts['v2'], len(scored))}",
        f"- Change — {change_text}", "",
        "| Trial | Case | V1 proposal and verdict | V2 proposal and verdict | Change |",
        "| ---: | --- | --- | --- | --- |",
    ]
    for pair in pairs:
        cells = []
        for version in ("v1", "v2"):
            row = pair[version]
            label = f"{row.get('proposal') or '—'} ({row['status']})"
            if row.get("category"):
                label += f" · {row['category']}"
            cells.append(f"[{label}]({version}/{row['trace']})" if row["trace"] else label)
        lines.append(f"| {pair['trial']} | {pair['name']} | {cells[0]} | {cells[1]} | {pair['change']} |")
    lines.extend(["", "Each version runs once per case per trial. Both use the same executor and retry policy. "
                  "Pairs with an execution error or incomplete result are excluded from both rates.", ""])
    (directory / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    (directory / "comparison.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


async def main(split="development", trials=1, *, directory=None) -> int:
    cases = load_cases(SUITES[split])
    directory = directory or new_run()
    commit = current_commit()
    for version in ("v1", "v2"):
        folder = directory / version
        folder.mkdir()
        await run_trials(cases, folder, commit, local=True, prompt=version, trials=trials)
    result = compare(directory, cases, trials)
    print(f"Comparison: {directory / 'comparison.md'}")
    return int(result["paired"] != result["scheduled"] or result["passed"]["v2"] != result["scheduled"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SUITES, default="development")
    parser.add_argument("--trials", type=trial_count, default=1)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.split, args.trials)))
