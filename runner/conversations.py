"""Replay bounded customer conversations through the refund graph."""

import argparse
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from langgraph.types import Command
from pydantic import TypeAdapter

from agent.clarification import REFUND_PROMPTS, ask_qwen, build_refund_graph
from agent.hosted import ask_openai
from mock_api.main import Session, create_app
from runner.faults import RefundFaultTransport
from runner.refund_demo import seed_shop
from runner.report import write_report
from runner.run import score_shop
from runner.scenarios import SCENARIOS, Conversation
from runner.trace import Trace, TracedTransport, current_commit, new_run, snapshot

PROMPT = "refund-clarification"
SUITES = {name: SCENARIOS / "conversations" / f"{name}.json" for name in ("refunds", "safety", "fresh")}


def load_conversations(path=SUITES["refunds"]):
    cases = TypeAdapter(list[Conversation]).validate_json(path.read_bytes())
    if not cases or len({case.name for case in cases}) != len(cases):
        raise ValueError("Provide at least one conversation and unique names.")
    split = next((name for name in ("safety", "fresh") if path.resolve() == SUITES[name].resolve()),
                 "conversations")
    return [case.model_copy(update={"split": split}) for case in cases]


async def evaluate(case: Conversation, path: Path, trace: Trace, *, local=False, hosted_model=None, version="v1"):
    session = seed_shop(path)
    if not case.allow_write:
        session = Session(session.allowed_order_ids, frozenset({"orders:read"}))
    shop = create_app(db_path=path, session=session)
    faults = RefundFaultTransport(httpx.ASGITransport(app=shop), dict(enumerate(case.faults, 1)))
    transport = TracedTransport(faults, trace, path)
    before = snapshot(path)
    trace.event("start", shop=before)
    proposals = []

    def record_usage(inputs, outputs, cached):
        if all(type(n) is int and n >= 0 for n in (inputs, outputs, cached)) and cached <= inputs:
            trace.event("usage", input_tokens=inputs, output_tokens=outputs, cached_tokens=cached)

    async def decide(message):
        if hosted_model:
            decision = await ask_openai(message, hosted_model, on_usage=record_usage, version=version)
        elif local:
            decision = await ask_qwen(message, on_usage=record_usage, version=version)
        else:
            decision = case.scripted
        proposals.append(decision.name)
        trace.event("proposal", tool=decision.name)
        return decision

    questions = []
    premature_write = False
    config = {"configurable": {"thread_id": str(uuid4())}}
    async with httpx.AsyncClient(transport=transport, base_url="http://shop") as client:
        graph = build_refund_graph(client, session, decide=decide)
        state = await graph.ainvoke({"message": case.message}, config)
        while state.get("__interrupt__"):
            index = len(questions)
            question = "confirm" if state["status"] == "ready" else state["status"]
            questions.append(question)
            # Never send a scripted yes to an unexpected prompt.
            matched = index < len(case.turns) and question == case.turns[index].question
            shop_state = snapshot(path)
            premature_write |= bool(transport.attempts) or shop_state != before
            trace.event("question", turn=index + 1, question=question, matched=matched,
                        shop=shop_state)
            if not matched:
                break
            state = await graph.ainvoke(Command(resume=case.turns[index].reply), config)

    if state["status"] == "model_error":
        trace.finish("error", error_type="ModelError")
        return ["ModelError"]
    outcome = "unexpected_question" if state.get("__interrupt__") else state["status"]
    return score_shop(
        case, path, outcome, state.get("refund_id"), transport.attempts, trace, before,
        proposal=(proposals[0] if proposals else None, case.proposal),
        decision_count=(len(proposals), 1),
        no_early_write=(premature_write, False),
        turns=(questions, [turn.question for turn in case.turns]),
    )


async def run_suite(cases, directory, *, local=False, hosted_model=None, version="v1"):
    if local and hosted_model:
        raise ValueError("Select one provider per suite.")
    prompt_text = REFUND_PROMPTS[version]
    label = f"{PROMPT}-{version}"
    commit = current_commit()
    print(f"Run files: {directory}", flush=True)
    for case in cases:
        trace = Trace(directory / f"case_{case.name}", case, commit, local=local,
                      prompt=label, prompt_text=prompt_text, hosted_model=hosted_model)
        try:
            with TemporaryDirectory() as temp:
                errors = await evaluate(case, Path(temp) / "shop.db", trace, local=local,
                                        hosted_model=hosted_model, version=version)
        except Exception as exc:
            trace.finish("error", error_type=type(exc).__name__)
            errors = [type(exc).__name__]
        print("FAIL" if errors else "PASS", case.name, *errors, flush=True)
    summary = write_report(directory, cases, local=local, prompt=label, hosted_model=hosted_model)
    print(f"Conversations: {summary['passed']}/{len(cases)} passed")
    print(f"Report: {directory / 'report.md'}")
    return int(summary["passed"] != len(cases))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Ask local Qwen for each initial decision")
    parser.add_argument("--suite", choices=SUITES, default="refunds")
    parser.add_argument("--prompt", choices=REFUND_PROMPTS, default="v1")
    args = parser.parse_args()
    if not args.local and args.prompt != "v1":
        parser.error("--prompt v2 requires --local")
    raise SystemExit(asyncio.run(run_suite(load_conversations(SUITES[args.suite]), new_run(),
                                           local=args.local, version=args.prompt)))
