"""Booking tools: prepare (never execute) bookings and cancellations, and read booking history."""
from backend.app.core.db import get_conn, one, rows
from backend.app.safety.guardrails import mask_pii
from backend.app.services import actions
from backend.app.tools.catalog import AREAS, customer_area, normalize_area
from backend.app.tools.registry import ToolContext, register


@register("prepare_booking",
          "Prepare a booking for the customer to confirm. This does NOT book or charge anything. After calling it, show the summary and ask the customer to confirm.",
          {"type": "object", "properties": {
              "provider_id": {"type": "string"},
              "slot_id": {"type": "integer", "description": "slot_id returned by check_availability"},
              "service_area": {"type": "string", "description": "Area where a home service is needed. Defaults to the customer's area."},
              "notes": {"type": "string", "description": "Short note for the provider, no phone numbers or addresses"}},
           "required": ["provider_id", "slot_id"]})
def prepare_booking(ctx: ToolContext, provider_id: str, slot_id: int, service_area: str | None = None,
                    notes: str | None = None) -> dict:
    with get_conn() as conn:
        p = one(conn, "SELECT category FROM providers WHERE id=?", (provider_id,))
        if not p:
            return {"error": "Unknown provider id."}
        if ctx.scope and p["category"] != ctx.scope:
            return {"error": "This provider belongs to a different service type. Hand off to the right agent."}
        area = normalize_area(service_area) if service_area else customer_area(conn, ctx.customer_id)
        if not area:
            return {"error": "That area is not served.", "served_areas": AREAS}
        if p["category"] == "home":
            serves = one(conn, "SELECT 1 AS ok FROM provider_areas WHERE provider_id=? AND area=?", (provider_id, area))
            if not serves:
                return {"error": f"This provider does not serve {area}. Search again for providers in that area."}
    res = actions.prepare_booking(ctx.session_id, ctx.customer_id, provider_id, int(slot_id), area,
                                  mask_pii(notes)[:120] if notes else None)
    ctx.flags["pending_created"] = res["pending_id"]
    return {"status": "awaiting_confirmation", **res,
            "instruction": "Show the summary and ask the customer to reply 'confirm' (or 'haan'). Do NOT say it is booked."}


@register("prepare_cancellation",
          "Prepare cancelling a confirmed booking. Shows the refund the policy allows. Does NOT cancel until the customer confirms.",
          {"type": "object", "properties": {"booking_id": {"type": "string", "description": "e.g. BK-1A2B3C"}},
           "required": ["booking_id"]})
def prepare_cancellation(ctx: ToolContext, booking_id: str) -> dict:
    res = actions.prepare_cancellation(ctx.session_id, ctx.customer_id, booking_id.strip().upper())
    ctx.flags["pending_created"] = res["pending_id"]
    return {"status": "awaiting_confirmation", **res,
            "instruction": "Show the refund amount and ask the customer to confirm the cancellation."}


@register("get_booking_history",
          "List this customer's bookings: ones made through this assistant (can be cancelled here) and earlier app bookings (view only).",
          {"type": "object", "properties": {
              "status": {"type": "string", "enum": ["all", "confirmed", "cancelled"], "description": "Filter for bookings made through this assistant"},
              "limit": {"type": "integer"}}})
def get_booking_history(ctx: ToolContext, status: str = "all", limit: int = 5) -> dict:
    ctx.flags["history_used"] = True
    limit = max(1, min(int(limit), 10))
    sql = ("SELECT id AS booking_id, service_name, slot_date, slot_time, price, status, refund_amount, service_area "
           "FROM bookings WHERE customer_id=?")
    params: list = [ctx.customer_id]
    if status != "all":
        sql += " AND status=?"; params.append(status)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    with get_conn() as conn:
        mine = rows(conn, sql, tuple(params))
        earlier = rows(conn, "SELECT pb.id AS booking_id, s.name AS service_name, pb.scheduled_for AS date, pb.status, "
                             "pb.quoted_price AS price FROM past_bookings pb JOIN services s ON s.id = pb.service_id "
                             "WHERE pb.customer_id=? ORDER BY pb.scheduled_for DESC LIMIT ?", (ctx.customer_id, limit))
    return {"made_with_assistant": mine, "earlier_app_bookings_view_only": earlier}


@register("lookup_booking",
          "Check one booking by id (only the customer's own): status, price, whether Sahulat marks it refund-eligible, and its payment record.",
          {"type": "object", "properties": {"booking_id": {"type": "string"}}, "required": ["booking_id"]})
def lookup_booking(ctx: ToolContext, booking_id: str) -> dict:
    ctx.flags["history_used"] = True
    bid = booking_id.strip().upper()
    with get_conn() as conn:
        b = one(conn, "SELECT id AS booking_id, service_name, slot_date, slot_time, price, status, refund_amount "
                      "FROM bookings WHERE id=? AND customer_id=?", (bid, ctx.customer_id))
        if b:
            return {"source": "assistant", **b}
        pb = one(conn, "SELECT pb.id AS booking_id, s.name AS service_name, pb.scheduled_for AS date, pb.status, "
                       "pb.quoted_price AS price, pb.channel, rc.refund_eligible "
                       "FROM past_bookings pb JOIN services s ON s.id=pb.service_id "
                       "LEFT JOIN refund_checks rc ON rc.booking_id = pb.id "
                       "WHERE pb.id=? AND pb.customer_id=?", (bid, ctx.customer_id))
        pay = rows(conn, "SELECT method, amount AS amount_pkr, paid_at FROM past_payments WHERE booking_id=? AND customer_id=?",
                   (bid, ctx.customer_id)) if pb else []
    if not pb:
        return {"error": "No booking with that id on your account."}
    elig = pb.pop("refund_eligible")
    pb["refund_eligible_per_sahulat_records"] = None if elig is None else bool(elig)
    if elig is None:
        pb["refund_note"] = "No refund-eligibility record for this booking. Apply the policy and offer a support ticket."
    return {"source": "app_history_view_only", **pb, "payments": pay}
