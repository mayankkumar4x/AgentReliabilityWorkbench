"""Use the same opening refund prompt and decision schema with the Responses API."""

import httpx

from agent.clarification import REFUND_PROMPTS
from agent.lookup import openai_key
from agent.refund import RefundDecision


async def ask_openai(message: str, model: str, *, on_usage, version="v1") -> RefundDecision:
    body = {
        "model": model, "store": False, "instructions": REFUND_PROMPTS[version], "input": message,
        "max_output_tokens": 256,
        "text": {"format": {
            "type": "json_schema", "name": "refund_decision", "strict": True,
            "schema": RefundDecision.model_json_schema(),
        }},
    }
    if model == "gpt-4.1-mini":
        body["temperature"] = 0
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        response = await client.post(
            "https://api.openai.com/v1/responses",
            headers={"Authorization": f"Bearer {openai_key()}"},
            json=body,
        )
    response.raise_for_status()
    data = response.json()
    usage = data.get("usage") or {}
    details = usage.get("input_tokens_details") or {}
    on_usage(usage.get("input_tokens"), usage.get("output_tokens"), details.get("cached_tokens", 0))
    parts = [part for item in data.get("output", []) if item.get("type") == "message"
             for part in item.get("content", [])]
    if data.get("status") != "completed" or len(parts) != 1 or parts[0].get("type") != "output_text":
        raise ValueError("Expected one completed refund decision.")
    return RefundDecision.model_validate_json(parts[0]["text"])
