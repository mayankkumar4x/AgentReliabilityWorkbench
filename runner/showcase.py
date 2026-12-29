"""One-shot browser demos use disposable shops and the same tools as the CLI."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from agent import local_chat, lookup, refund, ticket
from agent.actions import submit
from agent.clarification import understand_request
from mock_api.main import Session, create_app
from runner.faults import RefundFaultTransport
from runner.refund_demo import seed_shop
from runner.trace import snapshot


class Demo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: Literal["lookup", "refund", "ticket", "chat"]
    engine: Literal["scripted", "local", "structured", "hosted"]
    message: str = Field(min_length=1, max_length=500)
    fault: Literal["none", "timeout_before", "timeout_after", "both"] = "none"
    replay: bool = False
    consent: bool = Field(False, strict=True)


def require_openai(consent):
    if not consent:
        raise HTTPException(403, "Confirm OpenAI usage first.")
    try:
        lookup.openai_key()
    except ValueError as exc:
        raise HTTPException(422, "Configure OPENAI_API_KEY in .env.") from exc


def schedule(fault):
    if fault == "both":
        return {1: "timeout_after", 2: "timeout_after"}
    return {} if fault == "none" else {1: fault}


async def lookup_example(data, app):
    if data.engine == "hosted":
        require_openai(data.consent)
        decision = await lookup.decide(data.message)
    elif data.engine == "local":
        decision = await lookup.decide_local(data.message)
    else:
        decision = lookup.EXAMPLES.get(data.message)
        if not decision:
            raise HTTPException(422, "Choose a scripted lookup example.")
    return dict(proposal=decision.name, message=await lookup.execute(data.message, decision, shop_app=app))


async def refund_choice(data):
    if data.engine == "local":
        return await refund.native_decision(data.message)
    if data.engine == "structured":
        return await refund.structured_decision(data.message)
    parsed = understand_request({"message": data.message})
    if parsed["status"] != "ready":
        return lookup.OllamaFunction(name="clarify" if parsed["status"] == "missing_amount"
                                     else "unsupported", arguments={})
    return lookup.OllamaFunction(name="issue_refund", arguments={
        "order_id": parsed["order_id"], "amount_inr": f"{parsed['amount_minor']/100:.2f}"})


async def write_example(data, app, session, path):
    transport = RefundFaultTransport(httpx.ASGITransport(app=app), schedule(data.fault))
    attempts = []

    def observe(status):
        attempts.append(dict(status=status, **snapshot(path)))

    async with httpx.AsyncClient(transport=transport, base_url="http://shop") as api:
        started = perf_counter()
        if data.task == "refund":
            choice = await refund_choice(data)
            request = await refund.validate_refund(data.message, choice, api, session)
        else:
            if data.engine == "local":
                choice = await ticket.decide_ticket(data.message)
            else:
                match = ticket.COMPLAINT.fullmatch(data.message.strip())
                choice = ticket.TicketDecision(name="create_ticket" if match else "unsupported",
                                               order_id=match["order"] if match else "")
            request = ticket.validate_ticket(data.message, choice)
            if request and request.order_id not in session.allowed_order_ids:
                raise PermissionError
        result = dict(proposal=choice.name, attempts=attempts,
                      preflight_ms=round((perf_counter() - started) * 1000, 1))
        if request is None:
            return dict(result, message="No write requested.")
        key = str(uuid4())
        receipt = await submit(api, request, key, observe, replay_ticket=data.replay)
        if data.task == "refund" and receipt and data.replay:
            receipt = await submit(api, request, key, observe)
        if receipt is None:
            return dict(result, message="Unknown outcome. Both responses timed out.")
        label = (f"Refund #{receipt.refund_id} · INR {receipt.amount_minor/100:.2f}"
                 if data.task == "refund" else f"Ticket #{receipt.ticket_id} · {receipt.status}")
        return dict(result, message=label, key=key)


async def run_demo(data):
    if (data.engine == "hosted" and data.task != "lookup" or
            data.engine == "structured" and data.task != "refund" or
            data.task == "chat" and data.engine != "local"):
        raise HTTPException(422, "Choose a supported task and engine.")
    try:
        if data.task == "chat":
            return {"message": await asyncio.to_thread(local_chat.ask, data.message)}
        with TemporaryDirectory() as temp:
            path = Path(temp) / "shop.db"
            session = seed_shop(path)
            if data.task == "ticket":
                session = Session(frozenset({"101"}), frozenset({"tickets:write"}))
            app = create_app(db_path=path, session=session)
            if data.task == "lookup":
                result = await lookup_example(data, app)
            else:
                result = await write_example(data, app, session, path)
            return dict(result, shop=snapshot(path))
    except PermissionError as exc:
        raise HTTPException(403, "The demo session only allows order 101.") from exc
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, "Check the selected model, order number and request format.") from exc

