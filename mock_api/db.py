"""SQLite connections and local shop setup."""

import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
LOCAL_DB = Path(__file__).with_name("shop.db")

# Amounts are in paise. Keep sample orders separate from evaluation fixtures.
SAMPLE_ORDERS = (
    ("101", 50_000, "INR", "paid"),
    ("102", 100_000, "INR", "pending"),
    ("103", 75_000, "INR", "cancelled"),
)


def connect(path: Path = LOCAL_DB) -> sqlite3.Connection:
    """Open a shop connection. The caller is responsible for closing it."""
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize(db: sqlite3.Connection) -> None:
    """Upgrade older shops and create any missing tables before loading data."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(tickets)")}
    if columns and "idempotency_key" not in columns:
        # Preserve old tickets. New API requests always require a key.
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ALTER TABLE tickets ADD COLUMN idempotency_key TEXT")
            db.execute("CREATE UNIQUE INDEX tickets_by_key ON tickets(idempotency_key)")
    db.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def setup_local_shop() -> None:
    with closing(connect()) as db:
        initialize(db)
        with db:
            db.executemany(
                """
                INSERT INTO orders (order_id, amount_minor, currency, status)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(order_id) DO NOTHING
                """,
                SAMPLE_ORDERS,
            )
        print(f"Local shop: {LOCAL_DB}")
        for row in db.execute("SELECT * FROM orders ORDER BY order_id"):
            print(
                f"Order {row['order_id']} | {row['status']} | "
                f"{row['amount_minor']} minor units ({row['currency']})"
            )


if __name__ == "__main__":
    setup_local_shop()
