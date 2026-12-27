import asyncio
import json

import httpx
import pytest

from agent.clarification import REFUND_PROMPTS
from agent.refund import RefundDecision
from runner.compare_models import run
from runner.conversations import load_conversations


@pytest.mark.parametrize("mode", ["ok", "refusal", "missing_usage", "unknown_rate", "v2"])
def test_compare_models(tmp_path, monkeypatch, mode):
    version = "v2" if mode == "v2" else "v1"
    case = next(c for c in load_conversations() if c.name == "corrected")
    seen = []
    monkeypatch.setenv("OPENAI_API_KEY", "offline-secret")

    async def respond(self, request):
        body = json.loads(request.content)
        seen.append(request.url.host)
        text = case.scripted.model_dump_json()
        if request.url.host == "127.0.0.1":
            assert body["messages"][0]["content"] == REFUND_PROMPTS[version]
            assert body["messages"][1]["content"] == case.message
            data = {"done": True, "done_reason": "stop", "message": {"content": text},
                    "prompt_eval_count": 120, "eval_count": 15}
        else:
            assert request.url.host == "api.openai.com"
            assert body["input"] == case.message and body["instructions"] == REFUND_PROMPTS[version]
            assert body["text"]["format"]["schema"] == RefundDecision.model_json_schema()
            assert body["store"] is False and "200.50" not in body["input"]
            part = {"type": "refusal"} if mode == "refusal" else {"type": "output_text", "text": text}
            data = {"status": "completed", "output": [{"type": "message", "content": [part]}]}
            if mode != "missing_usage":
                data["usage"] = {"input_tokens": 100, "output_tokens": 10,
                                 "input_tokens_details": {"cached_tokens": 20}}
        return httpx.Response(200, json=data, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    model = "unpriced" if mode == "unknown_rate" else "gpt-4.1-mini"
    assert asyncio.run(run([case], tmp_path, model, version=version)) == int(mode == "refusal")
    assert seen == ["127.0.0.1", "api.openai.com"]
    report = json.loads((tmp_path / "models.json").read_text(encoding="utf-8"))
    local = report["providers"]["qwen"]
    hosted = report["providers"]["openai"]
    assert local["input_tokens"] == 120 and local["output_tokens"] == 15
    assert local["estimated_api_usd"] == 0 and local["passed"] == 1
    assert hosted["mode"] == "openai" and hosted["model"] == model
    assert hosted["errors"] == int(mode == "refusal")
    assert hosted["measured"] == int(mode != "missing_usage")
    if mode in ("unknown_rate", "missing_usage"):
        assert hosted["estimated_api_usd"] is None
    else:
        assert hosted["estimated_api_usd"] == pytest.approx(0.00005)
    assert (tmp_path / "models.md").is_file()
    for file in tmp_path.rglob("*"):
        if file.is_file():
            assert "offline-secret" not in file.read_text(encoding="utf-8")
