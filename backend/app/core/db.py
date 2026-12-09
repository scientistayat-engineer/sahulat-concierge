"""SQLite access. One short-lived connection per unit of work."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from backend.app.core.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT NOT NULL,
    area TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    wallet_balance REAL NOT NULL CHECK (wallet_balance >= 0)
);
CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL CHECK (category IN ('home','health','bills','education')),
    name TEXT NOT NULL,
    min_price REAL NOT NULL,
    max_price REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    service_id TEXT NOT NULL REFERENCES services(id),
    category TEXT NOT NULL,
    rating REAL NOT NULL,
    experience_years INTEGER NOT NULL,
    price REAL NOT NULL,
    verified INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS past_bookings (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    service_id TEXT NOT NULL,
    area TEXT,
    scheduled_for TEXT,
    status TEXT,
    quoted_price REAL,
    booked_at TEXT,
    channel TEXT
);
CREATE INDEX IF NOT EXISTS idx_past_customer ON past_bookings (customer_id, scheduled_for);
CREATE TABLE IF NOT EXISTS provider_areas (
    provider_id TEXT NOT NULL REFERENCES providers(id),
    area TEXT NOT NULL,
    PRIMARY KEY (provider_id, area)
);
CREATE TABLE IF NOT EXISTS availability (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id TEXT NOT NULL REFERENCES providers(id),
    slot_date TEXT NOT NULL,
    slot_time TEXT NOT NULL,
    is_booked INTEGER NOT NULL DEFAULT 0,
    UNIQUE (provider_id, slot_date, slot_time)
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    created_at TEXT NOT NULL,
    spent REAL NOT NULL DEFAULT 0,
    language TEXT NOT NULL DEFAULT 'en',
    active_agent TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    agent TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    session_id TEXT NOT NULL,
    provider_id TEXT NOT NULL REFERENCES providers(id),
    slot_id INTEGER NOT NULL REFERENCES availability(id),
    category TEXT NOT NULL,
    service_name TEXT NOT NULL,
    slot_date TEXT NOT NULL,
    slot_time TEXT NOT NULL,
    service_area TEXT NOT NULL,
    price REAL NOT NULL,
    notes TEXT,
    status TEXT NOT NULL CHECK (status IN ('confirmed','cancelled')),
    refund_amount REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    cancelled_at TEXT
);
CREATE TABLE IF NOT EXISTS wallet_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    session_id TEXT,
    booking_id TEXT,
    kind TEXT NOT NULL,
    amount REAL NOT NULL,
    balance_after REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory (
    customer_id TEXT NOT NULL REFERENCES customers(id),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (customer_id, key)
);
CREATE TABLE IF NOT EXISTS session_state (
    session_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (session_id, key)
);
CREATE TABLE IF NOT EXISTS pending_actions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('booking','cancellation','payment')),
    payload TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    agent TEXT,
    name TEXT NOT NULL,
    data TEXT,
    latency_ms REAL,
    tokens_in INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS handoffs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    category TEXT NOT NULL,
    reason TEXT NOT NULL,
    summary TEXT NOT NULL,
    booking_id TEXT,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    booking_id TEXT NOT NULL,
    provider_id TEXT NOT NULL REFERENCES providers(id),
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment TEXT,
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_reviews_provider ON reviews (provider_id, reviewed_at);
CREATE TABLE IF NOT EXISTS past_payments (
    id TEXT PRIMARY KEY,
    booking_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    method TEXT NOT NULL,
    amount REAL NOT NULL,
    paid_at TEXT,
    flagged INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_payments_customer ON past_payments (customer_id, paid_at);
CREATE TABLE IF NOT EXISTS refund_checks (
    booking_id TEXT PRIMARY KEY,
    refund_eligible INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS support_requests (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    booking_id TEXT,
    subject TEXT NOT NULL,
    message TEXT NOT NULL,
    request_date TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    triage_reply TEXT,
    triage_agent TEXT,
    ticket_id TEXT,
    triaged_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_avail_lookup ON availability (provider_id, slot_date, is_booked);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages (session_id, id);
CREATE INDEX IF NOT EXISTS idx_trace_session ON traces (session_id, turn_id, seq);
CREATE INDEX IF NOT EXISTS idx_booking_customer ON bookings (customer_id, status);
"""


@contextmanager
def get_conn():
    """Yield a connection; commit on success, roll back on any exception."""
    path = Path(settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql: str, params: tuple = ()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
