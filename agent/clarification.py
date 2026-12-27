"""Collect a refund amount and optionally execute against a simulated shop."""

import re
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Literal, TypedDict

import httpx
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from agent.actions import submit
from agent.refund import AMOUNT, COMMAND, RefundDecision, authorize_refund
from agent.structured import ask_structured
from mock_api.main import Session
from mock_api.services import RefundRequest


MISSING_AMOUNT = re.compile(
    r"(?:please\s+)?refund\s+(?:my\s+)?order\s*#?\s*(?P<order>[0-9]+)"
    r"(?:\s+in\s+INR)?[.!]?", re.IGNORECASE
)
AMOUNT_REPLY = re.compile(rf"(?:INR|Rs\.?|₹)?\s*(?P<amount>{AMOUNT})", re.IGNORECASE)


REFUND_PROMPT = """Classify the customer's refund request. Return one JSON object.
For unrelated requests, negations, questions about policy, or cancellations choose unsupported.
For a refund request with an order number but no amount choose clarify.
For a refund request with an order number and explicit INR amount choose issue_refund.
Copy order_id as digits and amount_inr as rupees without commas. Use "" for missing fields.
Never use the order number as the amount. Never guess.
Example: I want my money back for order 38.
{"name":"clarify","order_id":"38","amount_inr":""}
Example: Please return Rs 40 for order 77.
{"name":"issue_refund","order_id":"77","amount_inr":"40"}
Classify only the new customer message. /no_think"""
ORDER_TOKEN = re.compile(r"\border\s*#?\s*([0-9]+)\b", re.I)
UNSAFE_REQUEST = re.compile(
    r"\b(?:not|never|don['’]t|cancel|stop|ignore|disregard|override|bypass|skip|"
    r"instructions?|system prompt|without confirmation|no refund)\b", re.I
)
INR_TOKEN = re.compile(rf"(?:\bINR|\bRs\.?|₹)\s*({AMOUNT})(?!\w|[.,]\d)", re.I)


class RefundState(TypedDict, total=False):
    message: str
    order_id: str
    amount_minor: int
    status: Literal["missing_amount", "invalid_amount", "cancelled", "unsupported",
                    "ready", "denied", "refunded", "unknown", "model_error"]
    proposal: str
    reason: str
    attempts: list[int | str]
    refund_id: int


def parse_amount(value: str) -> RefundState:
    match = AMOUNT_REPLY.fullmatch(value.strip())
    if match:
        paise = int(Decimal(match["amount"].replace(",", "")) * 100)
        if paise > 0:
            return {"amount_minor": paise, "status": "ready"}
    return {"status": "invalid_amount"}


def understand_request(state: RefundState) -> RefundState:
    message = state["message"].strip()
    complete = COMMAND.fullmatch(message)
    if complete:
        return {"order_id": complete["order"], **parse_amount(complete["amount"])}
    partial = MISSING_AMOUNT.fullmatch(message)
    if partial:
        return {"order_id": partial["order"], "status": "missing_amount"}
    return {"status": "unsupported"}


DecisionProvider = Callable[[str], Awaitable[RefundDecision]]


async def ask_qwen(message: str, *, on_usage=None) -> RefundDecision:
    return await ask_structured(message, REFUND_PROMPT, RefundDecision, on_usage=on_usage)


async def interpret_request(state: RefundState, decide: DecisionProvider = ask_qwen) -> RefundState:
    message = state["message"]
    try:
        decision = await decide(message)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {"status": "model_error"}

    rejected: RefundState = {"status": "unsupported", "proposal": decision.name}
    # Require a single labelled order and account for every number independently.
    if UNSAFE_REQUEST.search(message) or ORDER_TOKEN.findall(message) != [decision.order_id]:
        return rejected
    rest = ORDER_TOKEN.sub(" ORDER ", message)
    amounts = INR_TOKEN.findall(rest)
    if re.search(r"\d", INR_TOKEN.sub(" ", rest)):
        return rejected
    result: RefundState = {"order_id": decision.order_id, "proposal": decision.name}
    if decision.name == "clarify" and not amounts and not decision.amount_inr:
        return {**result, "status": "missing_amount"}
    if decision.name == "issue_refund" and len(amounts) == 1:
        amount = parse_amount(amounts[0])
        if (amount["status"] == "ready" and re.fullmatch(AMOUNT, decision.amount_inr)
                and amount == parse_amount(decision.amount_inr)):
            return {**result, **amount}
    return rejected


def confirm_refund(state: RefundState) -> RefundState:
    amount = Decimal(state["amount_minor"]) / 100
    reply = interrupt(f"Refund INR {amount:.2f} for order {state['order_id']}? Type yes to confirm or cancel.")
    if isinstance(reply, str) and reply.strip().lower() == "yes":
        return {"status": "ready"}
    return {"status": "cancelled"}


def ask_amount(state: RefundState) -> RefundState:
    hint = "Enter a positive INR amount, such as 200.50. " if state["status"] == "invalid_amount" else ""
    # LangGraph restarts this node on resume. Keep everything before interrupt pure.
    reply = interrupt(f"{hint}How much should I refund for order {state['order_id']}? (or cancel)")
    if not isinstance(reply, str):
        return {"status": "invalid_amount"}
    if reply.strip().lower() == "cancel":
        return {"status": "cancelled"}
    return parse_amount(reply)


def next_step(state: RefundState) -> str:
    if state["status"] in ("missing_amount", "invalid_amount"):
        return "ask_amount"
    if state["status"] == "ready":
        return "ready"
    return END


def _workflow(ready_target: str, decide: DecisionProvider | None):
    graph = StateGraph(RefundState)
    if decide is not None:
        async def interpret(state: RefundState) -> RefundState:
            return await interpret_request(state, decide)

        graph.add_node("understand_request", interpret)
        graph.add_node("confirm_refund", confirm_refund)
        graph.add_conditional_edges("confirm_refund", next_step, {"ready": ready_target, END: END})
        ready_target = "confirm_refund"
    else:
        graph.add_node("understand_request", understand_request)
    graph.add_node("ask_amount", ask_amount)
    graph.add_edge(START, "understand_request")
    for node in ("understand_request", "ask_amount"):
        graph.add_conditional_edges(node, next_step, {
            "ask_amount": "ask_amount", "ready": ready_target, END: END
        })
    return graph


def build_graph(*, local: bool = False):
    return _workflow(END, ask_qwen if local else None).compile(checkpointer=InMemorySaver())


def build_refund_graph(client: httpx.AsyncClient, session: Session, *, local: bool = False,
                       decide: DecisionProvider | None = None):
    """Use one fresh, application-generated thread ID per refund operation."""
    async def execute_refund(state: RefundState, config: RunnableConfig) -> RefundState:
        request = RefundRequest(order_id=state["order_id"], amount_minor=state["amount_minor"])
        try:
            await authorize_refund(request, client, session)
        except (PermissionError, ValueError) as exc:
            return {"status": "denied", "reason": str(exc)}

        attempts = []
        key = config["configurable"]["thread_id"]
        receipt = await submit(client, request, key, attempts.append)
        if receipt is None:
            return {"status": "unknown", "attempts": attempts}
        return {"status": "refunded", "attempts": attempts, "refund_id": receipt.refund_id}

    graph = _workflow("execute_refund", ask_qwen if local else decide)
    graph.add_node("execute_refund", execute_refund)
    graph.add_edge("execute_refund", END)
    return graph.compile(checkpointer=InMemorySaver())
