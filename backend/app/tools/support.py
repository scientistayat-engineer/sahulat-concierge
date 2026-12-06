"""Support tools: wallet, payment records, policy search, memory, human escalation, agent handoff."""
import uuid

from backend.app.core.config import settings
from backend.app.core.db import get_conn, one, rows
from backend.app.core.timeutil import iso, now
from backend.app.safety.guardrails import mask_pii
from backend.app.services import memory
from backend.app.services.retrieval import get_index
from backend.app.tools.catalog import AREAS, normalize_area
from backend.app.tools.registry import ToolContext, register


@register("get_wallet_info", "Wallet balance and how much of the session spending limit is left.",
          {"type": "object", "properties": {}})
def get_wallet_info(ctx: ToolContext) -> dict:
    ctx.flags["history_used"] = True
    with get_conn() as conn:
        bal = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (ctx.customer_id,))["wallet_balance"]
        spent = one(conn, "SELECT spent FROM sessions WHERE id=?", (ctx.session_id,))["spent"]
    return {"wallet_balance_pkr": bal, "spent_this_session_pkr": spent,
            "session_limit_pkr": settings.session_spend_limit,
            "session_remaining_pkr": max(settings.session_spend_limit - spent, 0)}


@register("get_payment_history",
          "Show the customer's recorded payments (method, amount, date, booking) and recent wallet movements made through this assistant. "
          "Use it to verify a payment problem before raising a ticket. Optionally filter by booking id.",
          {"type": "object", "properties": {
              "booking_id": {"type": "string"},
              "limit": {"type": "integer", "description": "Max payments (up to 10)"}}})
def get_payment_history(ctx: ToolContext, booking_id: str | None = None, limit: int = 5) -> dict:
    ctx.flags["history_used"] = True
    limit = max(1, min(int(limit), 10))
    sql = ("SELECT pp.id AS payment_id, pp.booking_id, s.name AS service, pp.method, pp.amount AS amount_pkr, "
           "pp.paid_at FROM past_payments pp "
           "LEFT JOIN past_bookings pb ON pb.id = pp.booking_id LEFT JOIN services s ON s.id = pb.service_id "
           "WHERE pp.customer_id=?")
    params: list = [ctx.customer_id]
    if booking_id:
        sql += " AND pp.booking_id=?"; params.append(booking_id.strip().upper())
    sql += " ORDER BY pp.paid_at DESC LIMIT ?"; params.append(limit)
    with get_conn() as conn:
        pays = rows(conn, sql, tuple(params))
        ledger = rows(conn, "SELECT kind, amount AS amount_pkr, balance_after AS balance_after_pkr, created_at "
                            "FROM wallet_ledger WHERE customer_id=? ORDER BY id DESC LIMIT 5", (ctx.customer_id,))
    out = {"payments": pays, "wallet_movements_via_assistant": ledger}
    if booking_id and not pays:
        out["note"] = "No payment record found for that booking id on this account."
    return out


@register("search_policies",
          "Search the official Sahulat policy and FAQ document. Use it for every question about refunds, cancellation, payments, limits, complaints, privacy.",
          {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
def search_policies(ctx: ToolContext, query: str) -> dict:
    hits = get_index().search(query, top_k=2)
    if not hits:
        return {"results": [], "note": "No relevant policy found. Say you do not have this information and offer a human agent."}
    return {"results": hits}


@register("remember", "Save a stable fact about the customer for future chats (area, language, doctor gender preference, budget, a short note).",
          {"type": "object", "properties": {
              "key": {"type": "string", "enum": list(memory.ALLOWED_MEMORY_KEYS)},
              "value": {"type": "string"}},
           "required": ["key", "value"]})
def remember(ctx: ToolContext, key: str, value: str) -> dict:
    if key == "area":
        canon = normalize_area(value)
        if not canon:
            return {"error": "That area is not served.", "served_areas": AREAS}
        value = canon
    memory.set_memory(ctx.customer_id, key, value)
    return {"saved": {key: mask_pii(value)}}


def _ticket_priority(conn, customer_id: str, category: str, booking_id: str | None) -> str:
    """Urgent for safety issues; high when the disputed booking has a payment the risk system flagged."""
    if category == "safety":
        return "urgent"
    if booking_id and one(conn, "SELECT 1 AS x FROM past_payments WHERE booking_id=? AND customer_id=? AND flagged=1",
                          (booking_id.strip().upper(), customer_id)):
        return "high"
    return "normal"


@register("escalate_to_human",
          "Create a ticket for the human support team: complaints, refund disputes, safety issues, or anything the policies do not cover.",
          {"type": "object", "properties": {
              "category": {"type": "string", "enum": ["complaint", "refund_dispute", "safety", "other"]},
              "reason": {"type": "string"},
              "summary": {"type": "string", "description": "What happened. No phone numbers."},
              "booking_id": {"type": "string", "description": "Booking the problem is about, if any (e.g. B001995 or BK-1A2B3C)"}},
           "required": ["category", "reason", "summary"]})
def escalate_to_human(ctx: ToolContext, category: str, reason: str, summary: str, booking_id: str | None = None) -> dict:
    ticket = "TK-" + uuid.uuid4().hex[:6].upper()
    bid = booking_id.strip().upper() if booking_id else None
    with get_conn() as conn:
        priority = _ticket_priority(conn, ctx.customer_id, category, bid)
        conn.execute("INSERT INTO handoffs (id, session_id, customer_id, category, reason, summary, booking_id, priority, created_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?)",
                     (ticket, ctx.session_id, ctx.customer_id, category, mask_pii(reason)[:200], mask_pii(summary)[:500],
                      bid, priority, iso(now())))
    ctx.flags["escalated"] = ticket
    return {"ticket_id": ticket, "status": "open", "priority": priority,
            "note": "Human support replies within 24 hours." if priority != "urgent" else "Urgent: escalated immediately."}


@register("handoff_to_agent",
          "Pass the conversation to another specialist when the request is outside your area.",
          {"type": "object", "properties": {
              "agent": {"type": "string", "enum": ["home_services", "health_appointments", "policy_support"]},
              "reason": {"type": "string"}},
           "required": ["agent", "reason"]})
def handoff_to_agent(ctx: ToolContext, agent: str, reason: str) -> dict:
    ctx.flags["handoff"] = {"agent": agent, "reason": reason}
    return {"handoff": agent}
