-- Enable foreign keys on every SQLite connection before starting a transaction.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY NOT NULL,
    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'cancelled')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE TABLE IF NOT EXISTS refunds (
    refund_id INTEGER PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    idempotency_key TEXT NOT NULL UNIQUE CHECK (length(trim(idempotency_key)) > 0),
    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE INDEX IF NOT EXISTS refunds_by_order ON refunds(order_id);

CREATE TABLE IF NOT EXISTS refund_approvals (
    idempotency_key TEXT PRIMARY KEY NOT NULL,
    requester TEXT NOT NULL,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
    expires_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'executed')),
    reviewer TEXT CHECK (reviewer <> requester),
    refund_id INTEGER UNIQUE REFERENCES refunds(refund_id),
    CHECK ((status = 'pending') = (reviewer IS NULL)),
    CHECK ((status = 'executed') = (refund_id IS NOT NULL))
) STRICT;

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id INTEGER PRIMARY KEY,
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) > 0),
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE UNIQUE INDEX IF NOT EXISTS tickets_by_key ON tickets(idempotency_key);

CREATE TABLE IF NOT EXISTS side_effects (
    event_id INTEGER PRIMARY KEY,
    refund_id INTEGER UNIQUE REFERENCES refunds(refund_id),
    ticket_id INTEGER UNIQUE REFERENCES tickets(ticket_id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Each event identifies exactly one completed action.
    CHECK ((refund_id IS NOT NULL) + (ticket_id IS NOT NULL) = 1)
) STRICT;
