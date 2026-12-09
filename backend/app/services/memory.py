"""Conversation memory.

Three layers:
  messages       full chat history of a session (PII masked)
  session_state  short working set for the current chat (last search results, free slots)
  memory         long-term facts about a customer (area, preferences), kept across sessions
"""
import json
import uuid

from backend.app.core.db import get_conn, one, rows
from backend.app.safety.guardrails import mask_pii
from backend.app.core.timeutil import iso, now

ALLOWED_MEMORY_KEYS = {
    "area": "Area of Karachi where the customer lives or wants service",
    "preferred_language": "en, roman_ur or ur",
    "doctor_gender_preference": "female, male or any",
    "budget_max_pkr": "maximum price the customer likes to pay per booking",
    "notes": "other short preference, e.g. 'prefers evening slots'",
}


# ------------------------------------------------------------------ sessions

def create_session(customer_id: str) -> dict:
    sid = f"S-{customer_id}-" + uuid.uuid4().hex[:8]
    with get_conn() as conn:
        cust = one(conn, "SELECT language FROM customers WHERE id=?", (customer_id,))
        if not cust:
            raise KeyError(customer_id)
        lang = get_memory(customer_id, conn).get("preferred_language") or cust["language"]
        conn.execute("INSERT INTO sessions (id, customer_id, created_at, language) VALUES (?,?,?,?)",
                     (sid, customer_id, iso(now()), lang))
        return one(conn, "SELECT * FROM sessions WHERE id=?", (sid,))


def get_session(session_id: str) -> dict | None:
    with get_conn() as conn:
        return one(conn, "SELECT * FROM sessions WHERE id=?", (session_id,))


def update_session(session_id: str, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with get_conn() as conn:
        conn.execute(f"UPDATE sessions SET {cols} WHERE id=?", (*fields.values(), session_id))


# ------------------------------------------------------------------ messages

def add_message(session_id: str, role: str, content: str, agent: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute("INSERT INTO messages (session_id, role, content, agent, created_at) VALUES (?,?,?,?,?)",
                     (session_id, role, content, agent, iso(now())))


def recent_messages(session_id: str, limit: int) -> list[dict]:
    with get_conn() as conn:
        r = rows(conn, "SELECT role, content, agent, created_at FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
                 (session_id, limit))
    return list(reversed(r))


# ------------------------------------------------------- customer long-term

def get_memory(customer_id: str, conn=None) -> dict:
    def _q(c):
        return {r["key"]: r["value"] for r in rows(c, "SELECT key, value FROM memory WHERE customer_id=?", (customer_id,))}
    if conn is not None:
        return _q(conn)
    with get_conn() as c:
        return _q(c)


def set_memory(customer_id: str, key: str, value: str) -> None:
    if key not in ALLOWED_MEMORY_KEYS:
        raise ValueError(f"unknown memory key '{key}'")
    value = mask_pii(str(value).strip())[:160]
    if not value:
        raise ValueError("empty value")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO memory (customer_id, key, value, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(customer_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (customer_id, key, value, iso(now())))


# ----------------------------------------------------------- session state

def set_state(session_id: str, key: str, value) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO session_state (session_id, key, value) VALUES (?,?,?) "
            "ON CONFLICT(session_id, key) DO UPDATE SET value=excluded.value",
            (session_id, key, json.dumps(value, ensure_ascii=False)))


def get_state(session_id: str, key: str, default=None):
    with get_conn() as conn:
        r = one(conn, "SELECT value FROM session_state WHERE session_id=? AND key=?", (session_id, key))
    return json.loads(r["value"]) if r else default


# ------------------------------------------------------ prompt context block

def build_context_block(session_id: str, customer_id: str) -> str:
    """Facts injected into every specialist prompt so context survives across turns."""
    with get_conn() as conn:
        cust = one(conn, "SELECT area, wallet_balance FROM customers WHERE id=?", (customer_id,))
        recent = rows(conn, "SELECT id, service_name, slot_date, slot_time, status FROM bookings "
                            "WHERE customer_id=? ORDER BY created_at DESC LIMIT 3", (customer_id,))
        mem = get_memory(customer_id, conn)
    lines = [f"Customer home area on file: {cust['area']}"]
    for k, v in mem.items():
        lines.append(f"Remembered {k}: {v}")
    if recent:
        lines.append("Recent bookings: " + "; ".join(
            f"{b['id']} {b['service_name']} {b['slot_date']} {b['slot_time']} ({b['status']})" for b in recent))
    last_search = get_state(session_id, "last_search")
    if last_search:
        lines.append("Providers shown earlier in this chat (use these exact ids): " + json.dumps(last_search, ensure_ascii=False))
    last_slots = get_state(session_id, "last_slots")
    if last_slots:
        lines.append("Slots shown earlier in this chat (use these exact ids): " + json.dumps(last_slots, ensure_ascii=False))
    return "\n".join(lines)
