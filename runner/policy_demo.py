"""Compare two synthetic refund policies with the same simulated shop requests."""

import argparse
import asyncio
import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from agent.clarification import build_refund_graph
from agent.structured import MODEL
from mock_api.main import create_app
from runner.refund_demo import seed_shop
from runner.trace import current_commit, new_run, snapshot


# Independent expectations in paise. Never pass the expected decision to the graph.
CASES = (
    ("2026-01", 40000, "allow"),
    ("2026-02", 40000, "deny"),
    ("2026-01", 50000, "allow"),
    ("2026-01", 50001, "deny"),
    ("2026-02", 30000, "allow"),
    ("2026-02", 30001, "deny"),
)


async def evaluate(path, version, amount, expected, *, local, semantic=False):
    session = seed_shop(path)
    shop = create_app(db_path=path, session=session)
    message = f"Refund INR {Decimal(amount) / 100:.2f} for order 101."
    config = {"configurable": {"thread_id": str(uuid4())}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=shop), base_url="http://shop") as client:
        graph = build_refund_graph(client, session, policy_version=version, policy_local=local,
                                   semantic=semantic)
        state = await graph.ainvoke({"message": message}, config)
    evidence = state.get("policy", {})
    after = snapshot(path)
    allowed = expected == "allow"
    checks = {
        "retrieval": evidence.get("passage") == f"{version}/refund-limit",
        "application": evidence.get("decision") == expected,
        "outcome": state["status"] == ("refunded" if allowed else "denied"),
        "attempts": state.get("attempts", []) == ([201] if allowed else []),
        "shop": after == {"refunds": int(allowed), "events": int(allowed), "tickets": 0,
                          "refunded_minor": amount if allowed else 0},
    }
    return dict(version=version, amount_minor=amount, expected=expected, evidence=evidence,
                outcome=state["status"], shop=after, checks=checks, passed=all(checks.values()))


async def run(directory, *, local=False, semantic=False):
    print("Retrieval:", "semantic (all-minilm + ChromaDB)" if semantic else "keyword")
    print(f"Temporary shops | Policy evaluation: {MODEL if local else 'Python only'}", flush=True)
    rows = []
    for version, amount, expected in CASES:
        with TemporaryDirectory() as temp:
            row = await evaluate(Path(temp) / "shop.db", version, amount, expected, local=local,
                                 semantic=semantic)
        rows.append(row)
        evidence = row["evidence"]
        if "documents_embedded" in evidence:
            print(f"Index: {evidence['documents_embedded']} document embeddings generated, "
                  f"{evidence['records_updated']} records updated, {evidence['records_removed']} removed")
        if scores := evidence.get("scores"):
            print("Cosine similarity:", ", ".join(f"{k} {v:.3f}" for k, v in scores.items()))
        print("PASS" if row["passed"] else "FAIL", f"INR {amount / 100:.2f}",
              evidence.get("passage", "no passage"), evidence.get("decision", "missing"),
              row["outcome"], flush=True)
    counts = {key: sum(row["checks"][key] for row in rows) for key in rows[0]["checks"]}
    passed = sum(row["passed"] for row in rows)
    print(f"Retrieval {counts['retrieval']}/{len(rows)} | Policy application "
          f"{counts['application']}/{len(rows)} | End to end {passed}/{len(rows)}")
    report = directory / "policy.json"
    report.write_text(json.dumps({"head_commit": current_commit(), "model": MODEL if local else None,
                                  "passed": passed, "counts": counts, "cases": rows}, indent=2) + "\n",
                      encoding="utf-8")
    print(f"Report: {report}")
    return int(passed != len(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--semantic", action="store_true", help="Retrieve using local all-minilm embeddings")
    parser.add_argument("--local", action="store_true", help="Ask local Qwen to apply each retrieved passage")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(new_run(), local=args.local, semantic=args.semantic)))
