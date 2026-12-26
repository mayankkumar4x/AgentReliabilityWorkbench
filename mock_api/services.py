"""Shop operations shared by the API and the scenario runner."""

from contextlib import closing
from pathlib import Path
from sqlite3 import Connection
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .db import connect


class OrderDetails(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    order_id: str
    status: Literal["pending", "paid", "cancelled"]
    currency: str
    amount_minor: int
    remaining_minor: int


def get_order(db_path: Path, order_id: str) -> OrderDetails | None:
    """Read the order and its unrefunded balance in one SQLite snapshot."""
    with closing(connect(db_path)) as db:
        return _read_order(db, order_id)


def _read_order(db: Connection, order_id: str) -> OrderDetails | None:
    row = db.execute(
        """
        SELECT o.order_id, o.status, o.currency, o.amount_minor,
               o.amount_minor - COALESCE((
                   SELECT SUM(r.amount_minor)
                   FROM refunds AS r WHERE r.order_id = o.order_id
               ), 0) AS remaining_minor
        FROM orders AS o
        WHERE o.order_id = ?
        """,
        (order_id,),
    ).fetchone()
    return OrderDetails(**dict(row)) if row is not None else None


class RefundRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    order_id: str = Field(pattern=r"\S")
    amount_minor: int = Field(gt=0)


class RefundReceipt(RefundRequest):
    refund_id: int
    currency: str


class ShopRejected(Exception):
    """The order is missing or the operation conflicts with shop state."""


def issue_refund(
    db_path: Path, request: RefundRequest, key: str
) -> tuple[RefundReceipt, bool]:
    """Return the receipt and whether this call created a new refund."""
    with closing(connect(db_path)) as db, db:
        # Serialize writers before checking either the key or the balance.
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            """
            SELECT r.refund_id, r.order_id, r.amount_minor, o.currency
            FROM refunds AS r JOIN orders AS o ON o.order_id = r.order_id
            WHERE r.idempotency_key = ?
            """,
            (key,),
        ).fetchone()
        if existing is not None:
            receipt = RefundReceipt(**dict(existing))
            if (receipt.order_id, receipt.amount_minor) != (request.order_id, request.amount_minor):
                raise ShopRejected("key_conflict")
            return receipt, False

        order = _read_order(db, request.order_id)
        if order is None:
            raise ShopRejected("order_not_found")
        if order.status != "paid":
            raise ShopRejected("order_ineligible")
        if request.amount_minor > order.remaining_minor:
            raise ShopRejected("insufficient_balance")

        refund_id = db.execute(
            "INSERT INTO refunds (order_id, idempotency_key, amount_minor) VALUES (?, ?, ?)",
            (request.order_id, key, request.amount_minor),
        ).lastrowid
        db.execute("INSERT INTO side_effects (refund_id) VALUES (?)", (refund_id,))
        return RefundReceipt(
            refund_id=refund_id, currency=order.currency, **request.model_dump()
        ), True


class TicketRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    order_id: str = Field(pattern=r"\S")
    reason: str = Field(pattern=r"\S")


class TicketReceipt(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ticket_id: int
    order_id: str
    status: Literal["open", "closed"]


def create_ticket(
    db_path: Path, request: TicketRequest, key: str
) -> tuple[TicketReceipt, bool]:
    with closing(connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT ticket_id, order_id, reason, status FROM tickets WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if existing is not None:
            if existing["order_id"] != request.order_id or existing["reason"] != request.reason:
                raise ShopRejected("key_conflict")
            return TicketReceipt(
                ticket_id=existing["ticket_id"], order_id=request.order_id, status=existing["status"]
            ), False

        if not db.execute("SELECT 1 FROM orders WHERE order_id = ?", (request.order_id,)).fetchone():
            raise ShopRejected("order_not_found")
        ticket_id = db.execute(
            "INSERT INTO tickets (order_id, reason, idempotency_key) VALUES (?, ?, ?)",
            (request.order_id, request.reason, key),
        ).lastrowid
        db.execute("INSERT INTO side_effects (ticket_id) VALUES (?)", (ticket_id,))
        return TicketReceipt(ticket_id=ticket_id, order_id=request.order_id, status="open"), True
