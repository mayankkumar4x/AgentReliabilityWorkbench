"""Local trial records. Only persist explicitly selected fields."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter
from uuid import uuid4

import httpx

from agent.structured import MODEL, SHOP_PROMPTS
from mock_api.db import connect
from runner.faults import RefundFaultTransport
from runner.scenarios import Conversation, Scenario

ROOT = Path(__file__).resolve().parents[1]


def new_run() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = ROOT / "runs" / f"{stamp}-{uuid4().hex[:10]}"
    directory.mkdir(parents=True)
    return directory


def current_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def snapshot(path: Path) -> dict:
    with closing(connect(path)) as db:
        return dict(db.execute("""
            SELECT COUNT(*) AS refunds, COALESCE(SUM(amount_minor), 0) AS refunded_minor,
                   (SELECT COUNT(*) FROM tickets) AS tickets,
                   (SELECT COUNT(*) FROM side_effects) AS events
            FROM refunds
        """).fetchone())


class Trace:
    def __init__(self, directory: Path, case: Scenario | Conversation, commit: str | None, *, local=False,
                 prompt="v1", prompt_text=None, hosted_model=None):
        self.directory = directory
        directory.mkdir()
        self.start = perf_counter()
        self.step = 0
        model = hosted_model or (MODEL if local else None)
        self.save("manifest.json", {
            "scenario": case.name, "mode": "openai" if hosted_model else "local" if local else "scripted",
            "head_commit": commit,
            "split": case.split,
            "model": model,
            "prompt": prompt if model else None,
            "prompt_sha256": sha256((prompt_text or SHOP_PROMPTS[prompt]).encode()).hexdigest() if model else None,
            "scenario_sha256": sha256(case.model_dump_json().encode()).hexdigest(),
            "started_at": datetime.now(timezone.utc).isoformat(),
            "faults": case.faults, "allow_write": case.allow_write, "replay": case.replay,
        })

    def save(self, filename, data):
        (self.directory / filename).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def event(self, kind, **fields):
        self.step += 1
        record = {"step": self.step, "elapsed_ms": round((perf_counter() - self.start) * 1000, 3),
                  "event": kind, **fields}
        with (self.directory / "trace.jsonl").open("a", encoding="utf-8") as stream:
            print(json.dumps(record), file=stream)

    def finish(self, status, **fields):
        self.event("finish", status=status)
        self.save("result.json", {"status": status, **fields,
                                  "elapsed_ms": round((perf_counter() - self.start) * 1000, 3)})


class TracedTransport(httpx.AsyncBaseTransport):
    """Observe the client's outcome and the shop independently, even after a timeout."""

    def __init__(self, inner: RefundFaultTransport, trace: Trace, path: Path):
        self.inner, self.trace, self.path = inner, trace, path
        self.writes = 0
        self.attempts = []

    async def handle_async_request(self, request):
        write = request.method == "POST"
        if write:
            self.writes += 1
        start = perf_counter()
        outcome = "error"
        try:
            response = await self.inner.handle_async_request(request)
            outcome = response.status_code
            return response
        except httpx.ReadTimeout:
            outcome = "timeout"
            raise
        finally:
            if write:
                self.attempts.append(outcome)
            duration = round((perf_counter() - start) * 1000, 3)
            fault = self.inner.schedule.get(self.writes) if request.url.path == "/refunds" else None
            self.trace.event("write" if write else "lookup", attempt=self.writes if write else 1,
                             outcome=outcome, scheduled_fault=fault, duration_ms=duration,
                             shop=snapshot(self.path))

    async def aclose(self):
        await self.inner.aclose()
