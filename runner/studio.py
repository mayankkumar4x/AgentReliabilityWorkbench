"""Serve the local browser workbench with python -m runner.studio."""

import argparse
import asyncio
import json
from contextlib import closing
from pathlib import Path
from time import time
from typing import Literal
from uuid import UUID

import httpx
import uvicorn
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from agent.actions import submit
from agent.clarification import REFUND_PROMPTS, build_graph, build_refund_graph, understand_request
from agent.lookup import openai_model
from agent.policy import check_policy, load_catalog
from agent.refund import RefundDecision
from mock_api.db import connect, initialize
from mock_api.main import Session, create_app
from mock_api.services import RefundReceipt, RefundRequest, TicketRequest
from runner import compare, compare_models, compare_refunds, conversations, dashboard, demo, policy_demo, run
from runner.approval_demo import THRESHOLD
from runner.faults import RefundFaultTransport
from runner.showcase import Demo, require_openai, run_demo, schedule
from runner.trace import current_commit, new_run

UI = Path(__file__).with_name("studio_ui")
PRODUCTS = {
    "headphones": ("Studio Headphones", 249900),
    "speaker": ("Pocket Speaker", 149900),
    "camera": ("Instant Camera", 399900),
}
REVISIONS = Literal["2026-01", "2026-02"]
Suite = Literal["refunds", "safety", "fresh", "policy", "demo", "development", "heldout"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: UUID


class Purchase(Input):
    product: Literal["headphones", "speaker", "camera"]
    quantity: int = Field(ge=1, le=10, strict=True)


class Action(Input):
    order: str = Field(pattern=r"^[0-9]+$")
    action: Literal["lookup", "ticket", "refund", "reply"]
    message: str = Field(default="", max_length=320)
    local: bool = False
    version: Literal["v1", "v2"] = "v2"
    practice: bool = False
    policy: REVISIONS = "2026-01"
    semantic: bool = False
    fault: Literal["none", "timeout_before", "timeout_after", "both"] = "none"


class Review(Input):
    decision: Literal["approve", "reject"]


class Benchmark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suite: Suite
    mode: Literal["scripted", "local", "compare", "providers", "hosted", "hosted_compare"]
    version: Literal["v1", "v2"] = "v2"
    consent: bool = Field(False, strict=True)
    semantic: bool = False
    trials: int = Field(default=1, ge=1, le=10, strict=True)

    def check_options(self):
        if self.suite == "demo" and self.mode != "scripted":
            raise HTTPException(422, "The timeout walkthrough is scripted.")
        if self.suite == "policy" and self.mode not in ("local", "scripted"):
            raise HTTPException(422, "Select scripted or local for policy tests.")
        if self.semantic and self.suite != "policy":
            raise HTTPException(422, "Semantic retrieval requires the policy suite.")
        if self.trials > 1 and (self.suite not in run.SUITES or self.mode not in ("local", "compare")):
            raise HTTPException(422, "Trials require a local development or held-out evaluation.")
        if self.mode in ("hosted", "providers", "hosted_compare"):
            if self.suite not in conversations.SUITES:
                raise HTTPException(422, "OpenAI is available for conversation suites only.")
            require_openai(self.consent)


def setup(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    with closing(connect(path)) as db:
        initialize(db)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS purchases (
                number INTEGER PRIMARY KEY, request_key TEXT UNIQUE, product TEXT, quantity INTEGER,
                paid_at TEXT
            );
            CREATE TABLE IF NOT EXISTS operations (
                id TEXT PRIMARY KEY, order_id TEXT REFERENCES orders, policy TEXT, semantic INTEGER,
                fault TEXT, outcome TEXT, details TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)


def records(path):
    with closing(connect(path)) as db, db:
        db.execute("BEGIN")
        return {name: [dict(row) for row in db.execute(sql)] for name, sql in {
            "orders": """SELECT o.*, p.product,p.quantity,p.paid_at,
                    COALESCE((SELECT SUM(amount_minor) FROM refunds r WHERE r.order_id=o.order_id),0) refunded
                    FROM orders o JOIN purchases p ON o.order_id=CAST(1000+p.number AS TEXT)
                    ORDER BY p.number DESC""",
            "refunds": "SELECT * FROM refunds ORDER BY refund_id DESC",
            "tickets": "SELECT * FROM tickets ORDER BY ticket_id DESC",
            "approvals": """SELECT a.*, o.policy, CASE WHEN a.status IN ('pending','approved')
                   AND unixepoch()>=a.expires_at THEN 'expired' ELSE a.status END AS state
                   FROM refund_approvals a JOIN operations o ON o.id=a.idempotency_key ORDER BY a.rowid DESC""",
            "events": "SELECT * FROM side_effects ORDER BY event_id DESC",
            "operations": "SELECT * FROM operations ORDER BY rowid DESC",
        }.items()}


def shop(path, order, *, reviewer=False, fault="none"):
    caps = {"refunds:approve"} if reviewer else {"orders:read", "refunds:write", "tickets:write"}
    session = Session(frozenset({order}), frozenset(caps), "supervisor" if reviewer else "agent")
    app = create_app(db_path=path, session=session, approval_threshold=THRESHOLD)
    transport = RefundFaultTransport(httpx.ASGITransport(app=app), schedule(fault))
    return httpx.AsyncClient(transport=transport, base_url="http://shop"), session


async def scripted(message):
    parsed = understand_request({"message": message})
    name = {"ready": "issue_refund", "missing_amount": "clarify"}.get(parsed["status"], "unsupported")
    return RefundDecision(name=name, order_id=parsed.get("order_id", ""),
                          amount_inr=f"{parsed['amount_minor']/100:.2f}" if name == "issue_refund" else "")


def log(path, key, outcome, detail):
    with closing(connect(path)) as db, db:
        db.execute("UPDATE operations SET outcome=?, details=? WHERE id=?", (outcome, detail, key))


async def execute(path, active, data):
    key = str(data.key)
    config = {"configurable": {"thread_id": key}}
    for old, (_, api, _, until) in list(active.items()):
        if until <= time():
            active.pop(old)
            await api.aclose()
            log(path, old, "expired", "Conversation timed out")
    if data.action == "reply":
        if key not in active or active[key][2] != data.order:
            raise HTTPException(409, "Conversation ended. Start a new request.")
        graph, api, _, _ = active.pop(key)
        start = Command(resume=data.message)
    else:
        with closing(connect(path)) as db, db:
            if not db.execute("SELECT 1 FROM orders WHERE order_id=?", (data.order,)).fetchone():
                raise HTTPException(404, "Choose an existing order.")
            if not db.execute("INSERT OR IGNORE INTO operations VALUES (?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                              (key, data.order, data.policy, data.semantic, data.fault, "started", data.action)).rowcount:
                raise HTTPException(409, "Operation already submitted. Check Records.")
        api, session = shop(path, data.order, fault=data.fault)
        start = {"message": data.message}
    try:
        if data.action == "lookup":
            response = await api.get(f"/orders/{data.order}")
            response.raise_for_status()
            order = response.json()
            detail = f"Order #{data.order} is {order['status']}."
            if order["status"] == "paid":
                detail += f" Remaining balance INR {order['remaining_minor']/100:.2f}."
            result = {"status": "lookup", "message": detail}
        elif data.action == "ticket":
            if not data.message.strip():
                raise HTTPException(422, "Describe the issue first.")
            ticket = TicketRequest(order_id=data.order, reason=data.message.strip())
            receipt = await submit(api, ticket, key, lambda code: None)
            result = {"status": "ticket", "message": f"Ticket #{receipt.ticket_id} opened for order #{data.order}."}
        else:
            if data.action == "refund" and data.practice:
                graph = build_graph(local=data.local, version=data.version)
            elif data.action == "refund":
                graph = build_refund_graph(api, session, local=data.local, version=data.version,
                    decide=None if data.local else scripted, policy_version=data.policy,
                    policy_local=data.local, semantic=data.semantic)
            state = await graph.ainvoke(start, config)
            status = state["status"]
            detail = {
                "pending_approval": "Waiting for supervisor review. No refund has been issued.",
                "cancelled": "Request cancelled.",
                "unsupported": "Request declined. Use one order and one INR amount.",
                "unknown": "Both responses timed out. Check Records before trying again.",
                "model_error": "Qwen unavailable or invalid response. Check Ollama or use scripted mode.",
                "refunded": f"Refund #{state.get('refund_id')} confirmed for order #{data.order}.",
                "denied": state.get("reason", "Refund denied."),
            }.get(status)
            if state.get("__interrupt__"):
                active[key] = (graph, api, data.order, time() + 900)
                detail = state["__interrupt__"][0].value
            elif status == "ready":
                detail = (f"Practice complete · Order #{state['order_id']} · "
                          f"INR {state['amount_minor']/100:.2f}. No refund submitted.")
            result = {"status": status, "message": detail, "waiting": key in active,
                      "proposal": state.get("proposal"), "policy": state.get("policy"),
                      "attempts": state.get("attempts", [])}
        trace = " → ".join(map(str, result.get("attempts", [])))
        log(path, key, result["status"], f"{trace} {result['message']}".strip())
        return result
    except Exception:
        log(path, key, "error", "Check shop records before retrying")
        raise
    finally:
        if key not in active:
            await api.aclose()


async def review(path, data):
    key = str(data.key)
    with closing(connect(path)) as db:
        row = db.execute("""SELECT a.*,o.policy,o.semantic FROM refund_approvals a
                         JOIN operations o ON o.id=a.idempotency_key WHERE o.id=?""", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "Review not found.")
    order = row["order_id"]
    payload = RefundRequest(order_id=order, amount_minor=row["amount_minor"])
    headers = {"Idempotency-Key": key}
    async with shop(path, order, reviewer=True)[0] as api:
        response = await api.post("/refunds/review", headers=headers,
                                  json={**payload.model_dump(), "decision": data.decision})
        response.raise_for_status()
        status = response.json()["status"]
    if status == "approved":
        rule = await check_policy("refund amount limit", row["policy"], row["amount_minor"],
                                  local=False, semantic=bool(row["semantic"]))
        if rule["decision"] != "allow":
            raise HTTPException(409, "Current policy could not authorize this refund.")
        async with shop(path, order)[0] as api:
            receipt = await submit(api, payload, key, lambda code: None)
            if not isinstance(receipt, RefundReceipt):
                raise HTTPException(409, "Refund unconfirmed. Check Records.")
        status = "executed"
    log(path, key, status, f"Supervisor review · {status}")
    return {"status": status}


async def benchmark(data, folder, job):
    try:
        if data.suite == "demo":
            await run.run_suite(demo.demo_cases(), folder, current_commit())
        elif data.suite in run.SUITES:
            if data.mode == "compare":
                await compare.main(data.suite, data.trials, directory=folder)
            else:
                await run.run_trials(run.load_cases(run.SUITES[data.suite]), folder, current_commit(),
                                     local=data.mode == "local", prompt=data.version, trials=data.trials)
        elif data.suite == "policy":
            await policy_demo.run(folder, local=data.mode == "local", semantic=data.semantic)
        else:
            cases = conversations.load_conversations(conversations.SUITES[data.suite])
            if data.mode in ("compare", "hosted_compare"):
                model = openai_model() if data.mode == "hosted_compare" else None
                await compare_refunds.run(cases, folder, hosted_model=model)
            elif data.mode == "providers":
                await compare_models.run(cases, folder, openai_model(), version=data.version)
            else:
                await conversations.run_suite(cases, folder, local=data.mode == "local",
                    hosted_model=openai_model() if data.mode == "hosted" else None,
                    version="v1" if data.mode == "scripted" else data.version)
        job["state"] = "finished"
    except Exception as exc:
        job.update(state="error", error=type(exc).__name__)


def reports(root):
    saved = dashboard.collect(root)
    runs = saved["runs"]
    comparisons = {item["id"] for item in saved["comparisons"]}
    trials = {item["id"] for item in saved["trials"]}
    providers = {}
    for path in root.glob("*/models.json"):
        if not path.resolve().is_relative_to(root.resolve()):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            if all(isinstance(report["providers"][name], dict) for name in ("qwen", "openai")):
                providers[path.parent.name] = report["providers"]
        except (OSError, KeyError, ValueError, TypeError):
            continue
    for run in runs:
        parent = run["id"].rsplit("/", 1)[0]
        group = run["id"].split("/")[0]
        if parent in trials:
            run["trials"] = parent
        if group in comparisons:
            run["comparison"] = group
        if group in providers:
            run["providers"] = providers[group]
        for row in run["rows"]:
            row["writes"] = [dict(status=e.get("outcome"), refunds=e["shop"].get("refunds"))
                             for e in row.pop("events") if e.get("event") == "write"
                             and isinstance(e.get("shop"), dict)]
    for path in root.glob("*/policy.json"):
        if not path.resolve().is_relative_to(root.resolve()):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            rows = [dict(name=f"{r['version']} · INR {r['amount_minor']/100:.2f}",
                         status="passed" if r["passed"] else "failed", outcome=r["outcome"],
                         checks=r["checks"], evidence=r["evidence"], proposal=r["evidence"].get("decision"))
                    for r in report["cases"]]
            summary = dict(passed=report["passed"], scheduled=len(rows), split="policy",
                           model=report["model"] or "scripted", counts=report.get("counts"),
                           retrieval=rows[0]["evidence"].get("retrieval") if rows else None)
            runs.append(dict(id=path.parent.name, summary=summary, rows=rows))
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            continue
    return sorted(runs, key=lambda run: run["id"], reverse=True)


def make_app(path=None):
    path = path or dashboard.RUNS / "studio" / "shop.db"
    setup(path)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    active = {}
    lock = asyncio.Lock()
    job = {"state": "idle"}

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.method == "POST" and (request.headers.get("x-workbench") != "1" or
                request.headers.get("origin", "").rstrip("/") not in ("", str(request.base_url).rstrip("/"))):
            return JSONResponse({"detail": "Open the local workbench."}, 403)
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(httpx.HTTPError)
    async def shop_error(request, exc):
        return JSONResponse({"detail": "Shop request failed. Check the order, expiry and records."}, 409)

    @app.get("/api/state")
    def state():
        return dict(products=[dict(id=k, name=v[0], amount_minor=v[1]) for k, v in PRODUCTS.items()],
                    **records(path))

    @app.get("/api/health")
    def health():
        return {"app": "agent-reliability-workbench"}

    @app.get("/api/models")
    async def models():
        try:
            async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                response = await client.get("http://127.0.0.1:11434/api/tags")
                response.raise_for_status()
                names = [item["name"] for item in response.json()["models"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            names = []
        return {"qwen": "qwen3:4b" in names, "embedding": "all-minilm:latest" in names or "all-minilm" in names}

    @app.get("/api/catalog")
    def catalog():
        return load_catalog()

    @app.get("/api/preview/{suite}")
    def preview(suite: Suite):
        if suite == "policy":
            return {"cases": [dict(name=v, message=f"Refund INR {n/100:.2f} for order 101.",
                                   expected={"outcome": outcome}) for v, n, outcome in policy_demo.CASES]}
        if suite in conversations.SUITES:
            return {"cases": conversations.load_conversations(conversations.SUITES[suite]),
                    "prompts": REFUND_PROMPTS}
        if suite == "demo":
            return {"cases": demo.demo_cases()}
        return {"cases": run.load_cases(run.SUITES[suite]), "prompts": run.SHOP_PROMPTS}

    @app.post("/api/demo")
    async def tool_demo(data: Demo):
        return await run_demo(data)

    @app.post("/api/orders")
    def purchase(data: Purchase):
        with closing(connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            key = str(data.key)
            old = db.execute("SELECT * FROM purchases WHERE request_key=?", (key,)).fetchone()
            if old:
                if (old["product"], old["quantity"]) != (data.product, data.quantity):
                    raise HTTPException(409, "Order key already used.")
                return {"order": str(1000 + old["number"])}
            number = db.execute("INSERT INTO purchases(request_key,product,quantity) VALUES (?,?,?)",
                                (key, data.product, data.quantity)).lastrowid
            order = str(1000 + number)
            db.execute("INSERT INTO orders(order_id,amount_minor,currency,status) VALUES (?,?,'INR','pending')",
                       (order, PRODUCTS[data.product][1] * data.quantity))
            return {"order": order}

    @app.post("/api/orders/{order}/{action}")
    def update(order: int, action: Literal["pay", "cancel"]):
        status = "paid" if action == "pay" else "cancelled"
        with closing(connect(path)) as db, db:
            if not db.execute("UPDATE orders SET status=? WHERE order_id=? AND status='pending'",
                              (status, str(order))).rowcount:
                raise HTTPException(409, "Only pending orders can be paid or cancelled.")
            if status == "paid":
                db.execute("UPDATE purchases SET paid_at=CURRENT_TIMESTAMP WHERE number=?", (order - 1000,))
        return {"status": status}

    @app.post("/api/agent")
    async def agent(data: Action):
        async with lock:
            return await execute(path, active, data)

    @app.post("/api/review")
    async def supervisor(data: Review):
        async with lock:
            return await review(path, data)

    @app.post("/api/benchmark")
    async def start(data: Benchmark, tasks: BackgroundTasks):
        if job["state"] == "running":
            raise HTTPException(409, "A benchmark is already running.")
        data.check_options()
        folder = new_run()
        job.clear()
        job.update(state="running", id=folder.name, suite=data.suite, mode=data.mode, trials=data.trials)
        tasks.add_task(benchmark, data, folder, job)
        return job.copy()

    @app.get("/api/job")
    async def progress():
        return job.copy()

    @app.get("/api/reports")
    def history():
        return reports(dashboard.RUNS)

    @app.get("/dashboard")
    def traces():
        try:
            return FileResponse(dashboard.build(dashboard.RUNS))
        except SystemExit as exc:
            raise HTTPException(404, "Run a shop or conversation benchmark first.") from exc

    app.mount("/", StaticFiles(directory=UI, html=True))
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    uvicorn.run(make_app(), host="127.0.0.1", port=args.port)
