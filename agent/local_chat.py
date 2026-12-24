"""Send a single question to Qwen through the local Ollama API."""

import argparse

import httpx


def ask(question: str) -> str:
    response = httpx.post(
        "http://127.0.0.1:11434/api/chat",
        json={
            "model": "qwen3:4b",
            "messages": [{"role": "user", "content": question}],
            "stream": False,
            "think": True,
            "options": {"temperature": 0, "num_ctx": 2048},
        },
        timeout=120,
        trust_env=False,
    )
    response.raise_for_status()
    # Ollama separates thinking from the final answer. Only display the answer.
    content = response.json()["message"]["content"]
    return content.rsplit("</think>", 1)[-1].strip()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    args = parser.parse_args()
    try:
        answer = ask(args.question)
    except httpx.ConnectError:
        parser.exit(1, "Start Ollama and try again.\n")
    except httpx.HTTPError as exc:
        parser.exit(1, f"Local request failed: {exc}\n")
    if not answer:
        parser.exit(1, "Qwen returned no final answer.\n")
    print(answer)
