"""Run one interactive, offline refund conversation."""

import argparse
import asyncio
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from langgraph.types import Command

from agent.clarification import REFUND_PROMPTS, build_graph, build_refund_graph
from agent.structured import MODEL
from mock_api.main import create_app
from runner.faults import RefundFaultTransport, TimeoutKind
from runner.refund_demo import seed_shop, show_state


async def converse(graph, message: str) -> None:
    config = {"configurable": {"thread_id": str(uuid4())}}
    print("Customer:", message)
    state = await graph.ainvoke({"message": message}, config)
    if state.get("proposal"):
        print(f"{MODEL} proposed {state['proposal']}")
    if state["status"] == "model_error":
        print("No valid response from local Ollama. Check 'ollama list' and try again. No refund attempted.")
        return
    while state.get("__interrupt__"):
        print("Agent:", state["__interrupt__"][0].value)
        try:
            reply = input("Customer: ")
        except (EOFError, KeyboardInterrupt):
            reply = "cancel"
        state = await graph.ainvoke(Command(resume=reply), config)

    if policy := state.get("policy"):
        print("Policy:", policy.get("passage", "unavailable"), "| Decision:", policy["decision"])
    if state.get("attempts"):
        print("Refund attempts:", " -> ".join(map(str, state["attempts"])))
    if state["status"] in ("ready", "refunded"):
        amount = Decimal(state["amount_minor"]) / 100
        label = f"Confirmed refund #{state['refund_id']}" if state["status"] == "refunded" else "Ready for validation"
        print(f"{label} | Order {state['order_id']} | INR {amount:.2f}")
    elif state["status"] == "denied":
        print("Denied:", state["reason"])
    elif state["status"] == "unknown":
        print("Refund unconfirmed. Check the shop before requesting another refund.")
    elif state["status"] == "cancelled":
        print("Request cancelled.")
    else:
        print("Unsupported request. Try 'Refund order 101.'")


async def simulate(message: str, fault: TimeoutKind | None, *, local: bool = False, version="v1",
                   policy_version=None, semantic=False) -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "shop.db"
        session = seed_shop(path)
        shop = create_app(db_path=path, session=session)
        transport = RefundFaultTransport(httpx.ASGITransport(app=shop), {1: fault} if fault else {})
        print("Temporary shop only. Order 101 paid INR 1000.00. No real money moves.")
        async with httpx.AsyncClient(transport=transport, base_url="http://shop") as client:
            graph = build_refund_graph(client, session, local=local, version=version,
                                       policy_version=policy_version, policy_local=local, semantic=semantic)
            await converse(graph, message)
        show_state(path)


def run(message: str, *, local: bool = False, version="v1") -> None:
    print("Offline practice only. No refund will be issued.")
    asyncio.run(converse(build_graph(local=local, version=version), message))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("message", nargs="?", default="Refund order 101.")
    parser.add_argument("--execute", action="store_true", help="Submit to a disposable shop")
    parser.add_argument("--local", action="store_true", help="Interpret the first message with local Qwen")
    parser.add_argument("--prompt", choices=REFUND_PROMPTS, default="v1")
    parser.add_argument("--policy", help="Apply a policy revision such as 2026-02 with --execute")
    parser.add_argument("--semantic", action="store_true", help="Use local all-minilm with --policy")
    parser.add_argument("--fault", choices=["timeout_before", "timeout_after"])
    args = parser.parse_args()
    if args.semantic and not args.policy:
        parser.error("--semantic requires --policy")
    if not args.local and args.prompt != "v1":
        parser.error("--prompt v2 requires --local")
    if args.policy is not None and not args.execute:
        parser.error("--policy requires --execute")
    if args.execute:
        asyncio.run(simulate(args.message, args.fault, local=args.local, version=args.prompt,
                             policy_version=args.policy, semantic=args.semantic))
    elif args.fault:
        parser.error("--fault requires --execute")
    else:
        run(args.message, local=args.local, version=args.prompt)
