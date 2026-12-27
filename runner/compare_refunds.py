"""Compare refund prompt versions on identical conversations with one model."""

import argparse
import asyncio

from agent.lookup import openai_key, openai_model
from agent.structured import MODEL
from runner.compare import compare
from runner.conversations import SUITES, load_conversations, run_suite
from runner.trace import new_run


async def run(cases, directory, *, hosted_model=None):
    for version in ("v1", "v2"):
        folder = directory / version
        folder.mkdir()
        await run_suite(cases, folder, local=hosted_model is None,
                        hosted_model=hosted_model, version=version)
    result = compare(directory, cases, model=hosted_model or MODEL)
    print(f"Comparison: {directory / 'comparison.md'}")
    print(f"Paired: {result['paired']}/{result['scheduled']} | "
          f"V1 passed: {result['passed']['v1']} | V2 passed: {result['passed']['v2']}")
    for change in ("improved", "regressed", "unavailable"):
        names = [p["name"] for p in result["cases"] if p["change"] == change]
        if names:
            print(change, ", ".join(names))
    return int(result["paired"] != result["scheduled"] or result["passed"]["v2"] != result["scheduled"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=SUITES, default="safety")
    parser.add_argument("--openai", action="store_true", help="Use OpenAI twice per case. Charges apply.")
    args = parser.parse_args()
    if args.openai:
        openai_key()
    cases = load_conversations(SUITES[args.suite])
    raise SystemExit(asyncio.run(run(cases, new_run(), hosted_model=openai_model() if args.openai else None)))
