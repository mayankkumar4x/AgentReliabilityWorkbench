"""Bounded local Qwen decisions for shop operations."""

from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict


MODEL = "qwen3:4b"
SHOP_PROMPT = (
    "Choose one action. For an explicit refund request with an order number and an INR "
    "amount choose issue_refund. For an explicit request to open a ticket or raise a "
    "complaint with an order number and issue choose create_ticket. For missing details "
    "or questions choose clarify. For negations or unrelated requests choose unsupported. "
    "Copy order_id as digits and amount_inr in rupees without commas. Use empty strings "
    "for missing fields. Never invent details."
)


SHOP_PROMPTS = {
    "v1": SHOP_PROMPT,
    "v2": """Classify the user's intent. Return one JSON object. Apply the first matching rule.
1. A negative instruction, cancellation or unrelated request means unsupported.
2. A question or an incomplete request means clarify. Never guess an ID or amount.
3. A request to file a complaint or open a ticket about a problem with a numbered order
means create_ticket. No money is needed.
4. Only an affirmative refund command with BOTH a numeric order ID and a rupee amount
means issue_refund. Copy the rupees as a decimal string without commas.
Use empty strings for unused fields.

Examples
Do not return the money for #74.
{"name":"unsupported","order_id":"","amount_inr":""}
Please give me my money back for order 26.
{"name":"clarify","order_id":"","amount_inr":""}
Order 87 is late. Open a support ticket.
{"name":"create_ticket","order_id":"87","amount_inr":""}
Refund Rs 35.50 for order 93.
{"name":"issue_refund","order_id":"93","amount_inr":"35.50"}
I need a refund.
{"name":"clarify","order_id":"","amount_inr":""}

Classify only the new user message. /no_think""",
}


class ShopDecision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: Literal["issue_refund", "create_ticket", "clarify", "unsupported"]
    order_id: str
    amount_inr: str


async def decide_shop(message: str, version: str = "v1") -> ShopDecision:
    return await ask_structured(message, SHOP_PROMPTS[version], ShopDecision)


async def ask_structured[T: BaseModel](message: str, instructions: str, schema: type[T], *,
                                      on_usage=None) -> T:
    async with httpx.AsyncClient(timeout=120, trust_env=False) as ollama:
        response = await ollama.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": message},
                ],
                "format": schema.model_json_schema(),
                "stream": False,
                "think": False,
                "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 96},
            },
        )
    response.raise_for_status()
    data = response.json()
    if on_usage:
        on_usage(data.get("prompt_eval_count"), data.get("eval_count"), 0)
    if not data.get("done") or data.get("done_reason") != "stop":
        raise ValueError("Incomplete Ollama decision. No write attempted.")
    return schema.model_validate_json(data["message"]["content"])
