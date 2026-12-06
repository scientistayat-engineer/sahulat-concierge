"""Money-moving actions: booking and cancellation, plus the confirmation gate.

The LLM can only *prepare* these (a row in pending_actions). Executing one needs
an explicit yes from the user, which is detected in orchestrator.py or sent by
the UI button. Everything inside execute_* runs in one SQLite transaction, so a
failure half way leaves no partial booking and no lost money.
"""
import json
import uuid
from datetime import datetime, timedelta

from backend.app.core.config import settings
from backend.app.core.db import dumps, get_conn, one
from backend.app.safety.guardrails import GuardrailViolation, check_session_spend
from backend.app.safety.i18n import t
from backend.app.core.timeutil import iso, now, slot_dt

MIN_LEAD_MINUTES = 60


class ActionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ------------------------------------------------------------------- wallet

def debit(conn, customer_id: str, amount: float, session_id: str, booking_id: str | None, kind: str) -> float:
    cur = conn.execute(
        "UPDATE customers SET wallet_balance = wallet_balance - ? WHERE id=? AND wallet_balance >= ?",
        (amount, customer_id, amount))
    if cur.rowcount != 1:
        bal = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (customer_id,))["wallet_balance"]
        raise ActionError("insufficient_funds",
                          f"Your wallet balance is PKR {bal:,.0f}, which is not enough for PKR {amount:,.0f}.")
    bal = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (customer_id,))["wallet_balance"]
    conn.execute("INSERT INTO wallet_ledger (customer_id, session_id, booking_id, kind, amount, balance_after, created_at)"
                 " VALUES (?,?,?,?,?,?,?)", (customer_id, session_id, booking_id, kind, -amount, bal, iso(now())))
    return bal


def credit(conn, customer_id: str, amount: float, session_id: str, booking_id: str | None, kind: str) -> float:
    conn.execute("UPDATE customers SET wallet_balance = wallet_balance + ? WHERE id=?", (amount, customer_id))
    bal = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (customer_id,))["wallet_balance"]
    conn.execute("INSERT INTO wallet_ledger (customer_id, session_id, booking_id, kind, amount, balance_after, created_at)"
                 " VALUES (?,?,?,?,?,?,?)", (customer_id, session_id, booking_id, kind, amount, bal, iso(now())))
    return bal


# ------------------------------------------------------------------- policy

LATE_CANCEL_FEE_HOME = 200.0
FREE_CANCEL_HOURS = 2.0


def refund_amount(category: str, price: float, hours_before: float) -> float:
    """Mirrors 'Cancellations & rescheduling' in the policy FAQ: free up to 2 hours before the
    slot; after that a PKR 200 fee for home services and no fee for health or education."""
    if hours_before >= FREE_CANCEL_HOURS or category != "home":
        return float(price)
    return max(float(price) - LATE_CANCEL_FEE_HOME, 0.0)


# -------------------------------------------------------------- validations

def _session(conn, session_id: str) -> dict:
    s = one(conn, "SELECT * FROM sessions WHERE id=?", (session_id,))
    if not s:
        raise ActionError("no_session", "Session not found.")
    return s


def validate_booking(conn, session: dict, customer_id: str, provider_id: str, slot_id: int) -> dict:
    slot = one(conn, """
        SELECT a.id AS slot_id, a.slot_date, a.slot_time, a.is_booked, p.id AS provider_id, p.name AS provider_name,
               p.price, p.category, s.name AS service_name
        FROM availability a JOIN providers p ON p.id = a.provider_id JOIN services s ON s.id = p.service_id
        WHERE a.id = ? AND a.provider_id = ?""", (slot_id, provider_id))
    if not slot:
        raise ActionError("slot_not_found", "That provider and time slot combination does not exist.")
    if slot["is_booked"]:
        raise ActionError("slot_taken", "That slot has just been taken. Please choose another time.")
    start = slot_dt(slot["slot_date"], slot["slot_time"])
    if start < now() + timedelta(minutes=MIN_LEAD_MINUTES):
        raise ActionError("too_soon", "Bookings must be made at least 60 minutes before the slot.")
    clash = one(conn, "SELECT id FROM bookings WHERE customer_id=? AND status='confirmed' AND slot_date=? AND slot_time=?",
                (customer_id, slot["slot_date"], slot["slot_time"]))
    if clash:
        raise ActionError("time_conflict", f"You already have booking {clash['id']} at that date and time.")
    try:
        check_session_spend(session["spent"], slot["price"], settings.session_spend_limit)
    except GuardrailViolation as g:
        raise ActionError(g.code, g.message)
    bal = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (customer_id,))["wallet_balance"]
    if bal < slot["price"]:
        raise ActionError("insufficient_funds",
                          f"Your wallet balance is PKR {bal:,.0f}, but this costs PKR {slot['price']:,.0f}.")
    return slot


# ----------------------------------------------------------- pending actions

def _new_pending(conn, session_id: str, kind: str, payload: dict, amount: float, summary: str) -> str:
    conn.execute("UPDATE pending_actions SET status='superseded', resolved_at=? WHERE session_id=? AND status='pending'",
                 (iso(now()), session_id))
    pid = "PA-" + uuid.uuid4().hex[:8].upper()
    conn.execute("INSERT INTO pending_actions (id, session_id, kind, payload, amount, summary, created_at) VALUES (?,?,?,?,?,?,?)",
                 (pid, session_id, kind, dumps(payload), amount, summary, iso(now())))
    return pid


def prepare_booking(session_id: str, customer_id: str, provider_id: str, slot_id: int,
                    service_area: str, notes: str | None) -> dict:
    with get_conn() as conn:
        sess = _session(conn, session_id)
        slot = validate_booking(conn, sess, customer_id, provider_id, slot_id)
        summary = (f"{slot['service_name']} with {slot['provider_name']} on {slot['slot_date']} at {slot['slot_time']}"
                   f" ({service_area}). Estimated quote: PKR {slot['price']:,.0f}, charged from your Sahulat Wallet (the provider confirms the final quote).")
        payload = {"provider_id": provider_id, "slot_id": slot_id, "service_area": service_area, "notes": notes}
        pid = _new_pending(conn, session_id, "booking", payload, slot["price"], summary)
    return {"pending_id": pid, "kind": "booking", "summary": summary, "amount_pkr": slot["price"]}


def prepare_cancellation(session_id: str, customer_id: str, booking_id: str) -> dict:
    with get_conn() as conn:
        b = one(conn, "SELECT * FROM bookings WHERE id=? AND customer_id=?", (booking_id, customer_id))
        if not b:
            raise ActionError("booking_not_found", "I could not find that booking made through this assistant on your account.")
        if b["status"] != "confirmed":
            raise ActionError("already_cancelled", "That booking is already cancelled.")
        hours = (slot_dt(b["slot_date"], b["slot_time"]) - now()).total_seconds() / 3600
        if hours <= 0:
            raise ActionError("already_past", "That appointment time has already passed, so it cannot be cancelled.")
        refund = refund_amount(b["category"], b["price"], hours)
        fee = b["price"] - refund
        timing = "more than 2 hours before the slot, so it is free" if hours >= FREE_CANCEL_HOURS \
            else f"less than 2 hours before the slot, so a late cancellation fee of PKR {fee:,.0f} applies" if fee else \
            "less than 2 hours before the slot, with no late fee for this service type"
        summary = (f"Cancel {b['service_name']} booking {b['id']} on {b['slot_date']} at {b['slot_time']} ({timing}). "
                   f"Refund: PKR {refund:,.0f} of PKR {b['price']:,.0f} to your Sahulat Wallet.")
        pid = _new_pending(conn, session_id, "cancellation", {"booking_id": booking_id}, refund, summary)
    return {"pending_id": pid, "kind": "cancellation", "summary": summary, "refund_pkr": refund, "fee_pkr": fee}


def get_active_pending(session_id: str) -> tuple[dict | None, bool]:
    """Return (pending, expired). An expired request is closed as a side effect."""
    with get_conn() as conn:
        p = one(conn, "SELECT * FROM pending_actions WHERE session_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1",
                (session_id,))
        if not p:
            return None, False
        age = now() - datetime.strptime(p["created_at"], "%Y-%m-%d %H:%M:%S")
        if age > timedelta(minutes=settings.pending_ttl_minutes):
            conn.execute("UPDATE pending_actions SET status='expired', resolved_at=? WHERE id=?", (iso(now()), p["id"]))
            return None, True
        p["payload"] = json.loads(p["payload"])
        return p, False


# --------------------------------------------------------------- execution

def _exec_booking(conn, sess, customer_id, p) -> dict:
    pl = p["payload"]
    slot = validate_booking(conn, sess, customer_id, pl["provider_id"], pl["slot_id"])
    claimed = conn.execute("UPDATE availability SET is_booked=1 WHERE id=? AND is_booked=0", (pl["slot_id"],))
    if claimed.rowcount != 1:
        raise ActionError("slot_taken", "That slot has just been taken. Please choose another time.")
    booking_id = "BK-" + uuid.uuid4().hex[:6].upper()
    conn.execute(
        "INSERT INTO bookings (id, customer_id, session_id, provider_id, slot_id, category, service_name, slot_date, slot_time,"
        " service_area, price, notes, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'confirmed', ?)",
        (booking_id, customer_id, sess["id"], slot["provider_id"], slot["slot_id"], slot["category"], slot["service_name"],
         slot["slot_date"], slot["slot_time"], pl["service_area"], slot["price"], pl.get("notes"), iso(now())))
    bal = debit(conn, customer_id, slot["price"], sess["id"], booking_id, "booking_charge")
    conn.execute("UPDATE sessions SET spent = spent + ? WHERE id=?", (slot["price"], sess["id"]))
    return {"id": booking_id, "service": slot["service_name"], "provider": slot["provider_name"],
            "date": slot["slot_date"], "time": slot["slot_time"], "price": f"{slot['price']:,.0f}", "balance": f"{bal:,.0f}"}


def _exec_cancellation(conn, sess, customer_id, p) -> dict:
    b = one(conn, "SELECT * FROM bookings WHERE id=? AND customer_id=? AND status='confirmed'",
            (p["payload"]["booking_id"], customer_id))
    if not b:
        raise ActionError("booking_not_found", "That booking is no longer active.")
    hours = (slot_dt(b["slot_date"], b["slot_time"]) - now()).total_seconds() / 3600
    if hours <= 0:
        raise ActionError("already_past", "That appointment time has already passed.")
    refund = round(refund_amount(b["category"], b["price"], hours))
    conn.execute("UPDATE bookings SET status='cancelled', refund_amount=?, cancelled_at=? WHERE id=?",
                 (refund, iso(now()), b["id"]))
    conn.execute("UPDATE availability SET is_booked=0 WHERE id=?", (b["slot_id"],))
    if refund > 0:
        bal = credit(conn, customer_id, refund, sess["id"], b["id"], "cancellation_refund")
    else:
        bal = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (customer_id,))["wallet_balance"]
    return {"id": b["id"], "refund": f"{refund:,.0f}", "balance": f"{bal:,.0f}"}


_EXECUTORS = {"booking": (_exec_booking, "booking_done"), "cancellation": (_exec_cancellation, "cancel_done")}


def resolve_pending(session_id: str, customer_id: str, pending_id: str, decision: str, lang: str) -> dict:
    """Apply the customer's yes/no to a pending action. Returns {reply, executed, ok, kind, code}."""
    pending, expired = get_active_pending(session_id)
    if expired:
        return {"reply": t("expired", lang), "executed": False, "ok": False, "kind": None, "code": "expired"}
    if not pending or pending["id"] != pending_id:
        return {"reply": t("expired", lang), "executed": False, "ok": False, "kind": None, "code": "no_pending"}

    if decision != "confirm":
        with get_conn() as conn:
            conn.execute("UPDATE pending_actions SET status='cancelled', resolved_at=? WHERE id=?", (iso(now()), pending_id))
        return {"reply": t("declined", lang), "executed": False, "ok": True, "kind": pending["kind"], "code": "declined"}

    runner, msg_key = _EXECUTORS[pending["kind"]]
    try:
        with get_conn() as conn:
            sess = _session(conn, session_id)
            data = runner(conn, sess, customer_id, pending)
            conn.execute("UPDATE pending_actions SET status='confirmed', resolved_at=? WHERE id=?", (iso(now()), pending_id))
    except ActionError as e:
        with get_conn() as conn:
            conn.execute("UPDATE pending_actions SET status='failed', resolved_at=? WHERE id=?", (iso(now()), pending_id))
        return {"reply": t("action_failed", lang, reason=e.message), "executed": False, "ok": False,
                "kind": pending["kind"], "code": e.code}
    return {"reply": t(msg_key, lang, **data), "executed": True, "ok": True, "kind": pending["kind"],
            "code": "confirmed", "data": data}
