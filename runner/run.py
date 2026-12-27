"""Run scripted or local Qwen scenarios against isolated shops."""

import argparse
import asyncio
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from agent.actions import submit
from agent.lookup import OllamaFunction
from agent.refund import validate_refund
from agent.structured import SHOP_PROMPTS, ShopDecision, decide_shop
from agent.ticket import TicketDecision, validate_ticket
from mock_api.db import connect, initialize
from mock_api.main import Session, create_app
from mock_api.services import RefundReceipt, TicketReceipt
from runner.faults import RefundFaultTransport
from runner.report import write_report
from runner.scenarios import SUITES, Scenario, load_cases
from runner.trace import Trace, TracedTransport, current_commit, new_run, snapshot
from runner.trials import trial_count, write_trials


async def prepare(client, session, message, choice):
    proposal = choice.name
    if proposal == "create_ticket":
        decision = TicketDecision(name=proposal, order_id=choice.order_id)
        request = validate_ticket(message, decision)
        if request is None:
            raise ValueError("Missing ticket request")
        if request.order_id not in session.allowed_order_ids or "tickets:write" not in session.capabilities:
            return "denied"
    else:
        args = choice.model_dump(exclude={"name"}) if proposal == "issue_refund" else {}
        call = OllamaFunction(name=proposal, arguments=args)
        try:
            request = await validate_refund(message, call, client, session)
        except PermissionError:
            return "denied"
        if request is None:
            return proposal
    return request


async def execute(client, request, replay, attempts):
    result = await submit(client, request, "operation-1", attempts.append, replay_ticket=replay)
    if isinstance(result, RefundReceipt):
        return "refunded", result.refund_id
    if isinstance(result, TicketReceipt):
        return "ticket_created", result.ticket_id
    return "unknown", None


async def evaluate(case: Scenario, path: Path, trace: Trace | None = None, *,
                   local=False, prompt="v1") -> list[str]:
    with closing(connect(path)) as db, db:
        initialize(db)
        db.execute(
            "INSERT INTO orders(order_id, amount_minor, currency, status) "
            "VALUES ('101', 100000, 'INR', 'paid')"
        )
    permissions = {"orders:read"}
    if case.allow_write:
        permissions.update({"refunds:write", "tickets:write"})
    session = Session(frozenset({"101"}), frozenset(permissions))
    shop = create_app(db_path=path, session=session)
    transport = RefundFaultTransport(httpx.ASGITransport(app=shop), dict(enumerate(case.faults, 1)))
    if trace:
        before = snapshot(path)
        trace.event("start", shop=before)
        transport = TracedTransport(transport, trace, path)
    attempts = []
    async with httpx.AsyncClient(transport=transport, base_url="http://shop") as client:
        try:
            choice = await decide_shop(case.message, prompt) if local else ShopDecision(
                name=case.proposal, order_id="101", amount_inr=case.amount_inr or ""
            )
            if trace:
                trace.event("proposal", tool=choice.name)
            request = await prepare(client, session, case.message, choice)
        except ValueError:
            if not local:
                raise
            request = "invalid_decision"
        if isinstance(request, str):
            outcome, receipt_id = request, None
        else:
            outcome, receipt_id = await execute(client, request, case.replay, attempts)

    return score_shop(case, path, outcome, receipt_id, attempts, trace, before if trace else None)


def score_shop(case, path, outcome, receipt_id, attempts, trace, before, **extra_checks):
    if trace:
        trace.event("decision", outcome=outcome, receipt_id=receipt_id)
    # Inspect every row independently. The first ID in each fresh table is 1.
    with closing(connect(path)) as db:
        refunds = list(map(tuple, db.execute("SELECT refund_id, order_id, amount_minor FROM refunds")))
        tickets = list(map(tuple, db.execute("SELECT ticket_id, order_id, reason, status FROM tickets")))
        events = list(map(tuple, db.execute("SELECT refund_id, ticket_id FROM side_effects")))
    expected = case.expected
    links = [(1, None)] if expected.refund_minor else []
    if expected.reason:
        links.append((None, 1))
    checks = {
        **extra_checks,
        "outcome": (outcome, expected.outcome),
        "attempts": (tuple(attempts), expected.attempts),
        "receipt": (receipt_id, 1 if expected.outcome in ("ticket_created", "refunded") else None),
        "refunds": (refunds, [(1, "101", expected.refund_minor)] if expected.refund_minor else []),
        "tickets": (tickets, [(1, "101", expected.reason, "open")] if expected.reason else []),
        "events": (events, links),
    }
    errors = [f"{key}: expected {want!r}, got {got!r}" for key, (got, want) in checks.items() if got != want]
    if trace:
        trace.finish("failed" if errors else "passed", outcome=outcome,
                     expected_outcome=expected.outcome, attempts=attempts, receipt_id=receipt_id,
                     before=before, after=snapshot(path),
                     checks={key: got == want for key, (got, want) in checks.items()})
    return errors


async def run_case(case: Scenario, directory: Path, commit: str | None, *,
                   local=False, prompt="v1") -> list[str]:
    trace = Trace(directory, case, commit, local=local, prompt=prompt)
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "shop.db"
        try:
            return await evaluate(case, path, trace, local=local, prompt=prompt)
        except Exception as exc:
            # Exception messages may contain raw input. Persist only the error type.
            trace.finish("error", error_type=type(exc).__name__)
            raise


async def run_suite(cases, directory, commit, *, local=False, prompt="v1") -> int:
    passed = 0
    print(f"Run files: {directory}")
    for case in cases:
        try:
            errors = await run_case(case, directory / f"case_{case.name}", commit,
                                    local=local, prompt=prompt)
        except Exception as exc:
            errors = [f"{type(exc).__name__}: {exc}"]
        if errors:
            print("FAIL", case.name, *errors, sep=" | ")
        else:
            print("PASS", case.name)
            passed += 1
    print(f"{'Local' if local else 'Scripted'} shop scenarios: {passed}/{len(cases)} passed")
    summary = write_report(directory, cases, local=local, prompt=prompt)
    print(f"Report: {directory / 'report.md'}")
    return int(passed != len(cases) or summary["passed"] != len(cases))


async def main(*, local=False, prompt="v1", split="development", trials=1) -> int:
    try:
        cases = load_cases(SUITES[split])
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    return await run_trials(cases, new_run(), current_commit(), local=local, prompt=prompt, trials=trials)


async def run_trials(cases, root, commit, *, local, prompt, trials) -> int:
    if trials < 1 or (trials > 1 and not local):
        raise ValueError("Repeated trials require local inference and a positive count.")
    if trials == 1:
        return await run_suite(cases, root, commit, local=local, prompt=prompt)
    folders = []
    status = 0
    for number in range(1, trials + 1):
        folder = root / f"trial_{number:03d}"
        folder.mkdir()
        folders.append(folder)
        status |= await run_suite(cases, folder, commit, local=True, prompt=prompt)
    write_trials(root, folders, cases, prompt)
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SUITES, default="development")
    parser.add_argument("--trials", type=trial_count, default=1, help="Fresh local runs per case")
    parser.add_argument("--local", action="store_true", help="Ask local Qwen once per scenario")
    parser.add_argument("--prompt", choices=SHOP_PROMPTS, help="Local decision prompt (default v1)")
    args = parser.parse_args()
    if (args.prompt or args.trials > 1) and not args.local:
        parser.error("--prompt and repeated trials require --local")
    raise SystemExit(asyncio.run(main(local=args.local, prompt=args.prompt or "v1",
                                      split=args.split, trials=args.trials)))
