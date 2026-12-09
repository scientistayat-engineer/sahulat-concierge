"""Support-inbox triage: run the customer requests from the Data Pack through the concierge.

Each request belongs to a real customer and a real booking (the pack ties them together), so the
Policy & Support agent can verify the booking and payment before it escalates. Obvious junk
("asdfgh" / "test test") is filtered by plain rules and never reaches the LLM.
"""
import re

from backend.app.core.db import get_conn, one, rows
from backend.app.core.timeutil import iso, now
from backend.app.services import memory

_JUNK = re.compile(r"^(test|asdf\w*|qwerty\w*)(\s+(test|asdf\w*|qwerty\w*))*$")


def looks_like_junk(subject: str, message: str) -> bool:
    return bool(_JUNK.match(message.strip().lower()) or _JUNK.match(subject.strip().lower()))


def list_requests() -> list[dict]:
    with get_conn() as conn:
        return rows(conn, "SELECT sr.id, sr.customer_id, c.name AS customer_name, sr.booking_id, sr.subject, sr.message, "
                          "sr.request_date, sr.status, sr.triage_reply, sr.triage_agent, sr.ticket_id, sr.triaged_at "
                          "FROM support_requests sr JOIN customers c ON c.id = sr.customer_id ORDER BY sr.id")


def triage_request(concierge, request_id: str) -> dict:
    with get_conn() as conn:
        req = one(conn, "SELECT * FROM support_requests WHERE id=?", (request_id,))
    if not req:
        raise KeyError(request_id)
    if req["status"] != "new":
        return {**req, "already_done": True}

    if looks_like_junk(req["subject"], req["message"]):
        status, reply, agent, ticket = "junk", "Marked as junk: no real request in this message.", None, None
        trace = []
    else:
        sess = memory.create_session(req["customer_id"])
        out = concierge.handle_message(sess["id"], f"{req['message']} (booking {req['booking_id']})")
        status, reply, agent, trace = "triaged", out["reply"], out["agent"], out["trace"]
        with get_conn() as conn:
            t = one(conn, "SELECT id FROM handoffs WHERE session_id=? ORDER BY created_at DESC LIMIT 1", (sess["id"],))
        ticket = t["id"] if t else None
        if ticket:
            status = "escalated"

    with get_conn() as conn:
        conn.execute("UPDATE support_requests SET status=?, triage_reply=?, triage_agent=?, ticket_id=?, triaged_at=? WHERE id=?",
                     (status, reply, agent, ticket, iso(now()), request_id))
    return {"id": request_id, "status": status, "reply": reply, "agent": agent, "ticket_id": ticket, "trace": trace}
