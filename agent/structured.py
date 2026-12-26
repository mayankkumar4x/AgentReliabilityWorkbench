"""Bounded local Qwen decisions for shop operations."""

import httpx
from pydantic import BaseModel


async def ask_structured[T: BaseModel](message: str, instructions: str, schema: type[T]) -> T:
    async with httpx.AsyncClient(timeout=120, trust_env=False) as ollama:
        response = await ollama.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": "qwen3:4b",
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
    if not data.get("done") or data.get("done_reason") != "stop":
        raise ValueError("Incomplete Ollama decision. No write attempted.")
    return schema.model_validate_json(data["message"]["content"])
