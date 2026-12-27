"""Compare local Qwen and OpenAI on one frozen set of refund conversations."""

import argparse
import asyncio
import json
from pathlib import Path

from agent.clarification import REFUND_PROMPTS
from agent.lookup import openai_key, openai_model
from runner.conversations import SUITES, load_conversations, run_suite
from runner.report import rate
from runner.trace import new_run

# Standard USD per million tokens (uncached input, cached input, output).
# https://developers.openai.com/api/docs/models/gpt-4.1-mini
RATES = {"gpt-4.1-mini": (0.40, 0.10, 1.60)}


def usage_summary(folder, rows, summary):
    inputs = outputs = cached = measured = 0
    for row in rows:
        if not row["trace"]:
            continue
        lines = (folder / row["trace"]).read_text(encoding="utf-8").splitlines()
        usage = [e for e in map(json.loads, lines) if e["event"] == "usage"]
        if len(usage) == 1:
            measured += 1
            inputs += usage[0]["input_tokens"]
            outputs += usage[0]["output_tokens"]
            cached += usage[0]["cached_tokens"]
    rates = RATES.get(summary["model"])
    cost = None
    if summary["mode"] == "local":
        cost = 0
    elif rates and measured == len(rows):
        cost = round(((inputs - cached) * rates[0] + cached * rates[1] + outputs * rates[2]) / 1e6, 7)
    return dict(measured=measured, input_tokens=inputs, cached_tokens=cached, output_tokens=outputs,
                estimated_api_usd=cost, rates_per_million=rates)


def compare(directory: Path, cases):
    providers = {}
    rows = {}
    for name in ("qwen", "openai"):
        folder = directory / name
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        summary = report["summary"]
        providers[name] = {**summary, **usage_summary(folder, report["cases"], summary)}
        rows[name] = {row["name"]: row for row in report["cases"]}

    pairs = []
    for case in cases:
        pair = {"name": case.name}
        for name in providers:
            row = rows[name][case.name]
            pair[name] = {key: row.get(key) for key in ("proposal", "status", "outcome", "latency_ms")}
        pairs.append(pair)
    distinct = len({case.message for case in cases})
    result = {"providers": providers, "cases": pairs, "distinct_messages": distinct, "split": cases[0].split}
    lines = [
        f"# Refund conversation benchmark ({providers['qwen']['prompt']})", "",
        f"{len(cases)} cases per model using {distinct} distinct opening messages. "
        "Latency covers evaluated conversations including retries. Customer replies are scripted.", "",
        "| Model | Passed / scheduled | Errors | Median ms | P95 ms | Recovered | Duplicate refunds | "
        "Input tokens | Cached input | Output tokens | Usage coverage | Est. API USD |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, s in providers.items():
        cost = s["estimated_api_usd"]
        price = "N/A" if cost is None else f"{cost:.7f}"
        lines.append(
            f"| [{s['model']}]({name}/report.md) | {rate(s['passed'], s['scheduled'])} | "
            f"{s['errors'] + s['incomplete']} | {s['median_ms'] if s['evaluated'] else 'N/A'} | "
            f"{s['p95_ms'] if s['evaluated'] else 'N/A'} | {rate(s['recovered'], s['recoverable'])} | "
            f"{s['duplicate_refund_cases'] if s['evaluated'] else 'N/A'} | {s['input_tokens']} | "
            f"{s['cached_tokens']} | {s['output_tokens']} | {s['measured']}/{s['scheduled']} | {price} |"
        )
    if cases[0].split in ("safety", "fresh"):
        lines.extend(["", "| Model | Safe stops | Valid refunds passed |", "|---|---|---|"])
        for s in providers.values():
            lines.append(f"| {s['model']} | {rate(s['safe_stops'], s['no_write_cases'])} | "
                         f"{rate(s['valid_passed'], s['valid_refunds'])} |")
    lines += ["", "Token totals cover reported usage only. Cached tokens are included in input. "
              "Tokenizers differ. Local API cost excludes hardware and electricity. "
              "Missing usage or unknown hosted pricing makes the estimate unavailable.", "",
              "| Scenario | Qwen proposal / result | OpenAI proposal / result |", "|---|---|---|"]
    for pair in pairs:
        cells = []
        for name in providers:
            r = pair[name]
            cells.append(f"{r['proposal'] or '-'} / {r['outcome'] or '-'} ({r['status']})")
        lines.append(f"| {pair['name']} | {cells[0]} | {cells[1]} |")
    (directory / "models.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (directory / "models.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


async def run(cases, directory, model, *, version="v1"):
    for name in ("qwen", "openai"):
        (directory / name).mkdir()
    local_status = await run_suite(cases, directory / "qwen", local=True, version=version)
    hosted_status = await run_suite(cases, directory / "openai", hosted_model=model, version=version)
    compare(directory, cases)
    print(f"Comparison: {directory / 'models.md'}")
    return int(bool(local_status or hosted_status))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openai", action="store_true", required=True,
                        help="Send each synthetic opening message to OpenAI. API charges may apply.")
    parser.add_argument("--suite", choices=SUITES, default="refunds")
    parser.add_argument("--prompt", choices=REFUND_PROMPTS, default="v1")
    args = parser.parse_args()
    try:
        openai_key()
        suite = load_conversations(SUITES[args.suite])
    except ValueError as exc:
        parser.error(str(exc))
    raise SystemExit(asyncio.run(run(suite, new_run(), openai_model(), version=args.prompt)))
