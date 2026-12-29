"""Show the same refund from the caller's and the shop's perspectives."""

import asyncio
import json

from runner.run import run_suite
from runner.scenarios import load_cases
from runner.trace import current_commit, new_run


EXAMPLES = {
    "timeout_before": "Request lost before commit",
    "timeout_after": "Receipt lost after commit",
    "both_receipts_lost": "Both receipts lost",
    "no_write_permission": "Read-only session",
}


def demo_cases():
    suite = {case.name: case for case in load_cases()}
    return [suite[name] for name in EXAMPLES]


async def main() -> int:
    cases = demo_cases()
    directory = new_run()
    print("Offline demo | Scripted refund proposal | Fresh shop per case")
    print(cases[0].message, flush=True)
    status = await run_suite(cases, directory, current_commit())
    print("\nCompare the HTTP responses with the committed refund count.")
    print(f"{'Scenario':<28} {'Agent saw':<19} {'Rows after writes':<19} Final outcome")
    print("-" * 80)
    for name, label in EXAMPLES.items():
        folder = directory / f"case_{name}"
        result_path = folder / "result.json"
        if not result_path.exists():
            print(f"{label:<28} Missing result")
            return 1
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if result["status"] == "error":
            print(f"{label:<28} {result['error_type']}")
            continue
        events = (folder / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        writes = [event for event in map(json.loads, events) if event["event"] == "write"]
        responses = " -> ".join(str(w["outcome"]) for w in writes) or "No write"
        rows = " -> ".join(str(w["shop"]["refunds"]) for w in writes) or "-"
        print(f"{label:<28} {responses:<19} {rows:<19} {result['outcome']}")
    print("\n201 creates a refund. 200 returns an existing receipt.")
    print("Only the evaluator can see the database after a timeout.")
    return status


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
