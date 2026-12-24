"""Shop operations shared by the API and the scenario runner."""

from contextlib import closing
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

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
