"""Build an offline HTML snapshot from completed local benchmark reports."""

import argparse
import json
from pathlib import Path
import re
import webbrowser

RUNS = Path(__file__).resolve().parents[1] / "runs"


def read_case(folder, row):
    name = row["name"]
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise ValueError("Invalid scenario name")
    case = (folder / f"case_{name}").resolve()
    if case.parent != folder.resolve():
        raise ValueError("Invalid scenario directory")
    result = dict(row, events=[])
    result.pop("trace", None)
    for filename in ("result.json", "trace.jsonl"):
        path = case / filename
        if path.is_symlink():
            continue
        try:
            raw = path.read_text(encoding="utf-8")
            if filename == "result.json":
                saved = json.loads(raw)
                result["expected"] = saved.get("expected_outcome")
                result["checks"] = saved.get("checks", {})
            else:
                events = [json.loads(line) for line in raw.splitlines()]
                if all(isinstance(e, dict) for e in events):
                    result["events"] = events
        except (OSError, ValueError, AttributeError):
            continue
    return result


def collect(root: Path):
    data = {"runs": [], "comparisons": [], "trials": [], "skipped": 0}
    kinds = {"report.json": "runs", "comparison.json": "comparisons", "trials.json": "trials"}
    for path in sorted(root.rglob("*.json"), reverse=True):
        kind = kinds.get(path.name)
        if not kind or not path.resolve().is_relative_to(root.resolve()):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            rows = report["cases"]
            if not isinstance(rows, list) or not rows or not all(
                isinstance(r, dict) and isinstance(r.get("name"), str) for r in rows
            ):
                raise ValueError("Missing cases")
            summary = report["summary"] if kind != "comparisons" else {
                key: value for key, value in report.items() if key != "cases"
            }
            if not isinstance(summary, dict) or "passed" not in summary or "scheduled" not in summary:
                raise ValueError("Missing summary")
            if summary.get("prompt") is not None and not isinstance(summary["prompt"], str):
                raise ValueError("Invalid prompt")
            if kind == "comparisons" and (
                not isinstance(summary["passed"], dict)
                or not all(isinstance(r.get(v), dict) for r in rows for v in ("v1", "v2"))
            ):
                raise ValueError("Invalid comparison")
            if kind == "trials" and (
                not isinstance(summary.get("trials"), int) or not 0 < summary["trials"] <= summary["scheduled"]
                or not all(isinstance(summary.get(key), dict) for key in ("all_passed", "same_action"))
            ):
                raise ValueError("Invalid trials")
            if kind == "runs":
                rows = [read_case(path.parent, row) for row in rows]
            item = {"id": path.parent.relative_to(root).as_posix(), "summary": summary, "rows": rows}
            data[kind].append(item)
        except (KeyError, TypeError, ValueError, OSError):
            data["skipped"] += 1
    return data


def build(root: Path) -> Path:
    data = collect(root)
    if not data["runs"]:
        raise SystemExit("No readable run reports. Run python -m runner.demo first.")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    payload = json.dumps(data, allow_nan=False).replace("<", r"\u003c")
    output = root / "dashboard.html"
    if output.is_symlink():
        raise ValueError("Dashboard output must be a regular file")
    output.write_text(template.replace("<!--RUN_DATA-->", payload), encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-open", action="store_true", help="Only generate the HTML file")
    args = parser.parse_args()
    output = build(RUNS)
    print(f"Dashboard: {output}")
    if not args.no_open:
        webbrowser.open(output.as_uri())


if __name__ == "__main__":
    main()
