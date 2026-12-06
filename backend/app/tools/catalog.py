"""Catalogue tools: find providers, check their slots, read their reviews."""
import re
from datetime import timedelta

from backend.app.core.db import get_conn, one, rows
from backend.app.core.timeutil import now, slot_dt
from backend.app.safety.guardrails import mask_pii
from backend.app.services import actions, memory
from backend.app.services.geo import order_by_nearness
from backend.app.services.provider_insights import provider_stats, trust_score
from backend.app.services.seed import AREAS
from backend.app.tools.registry import ToolContext, register

SERVICE_KEYWORDS = {
    "S001": ["ac ", " ac", "a/c", "air condition", "cooling", "split"],
    "S002": ["electric", "bijli", "wiring", "switch", "fan", "short circuit"],
    "S003": ["plumb", "nalka", "pipe", "leak", "tap", "geyser", "drain"],
    "S004": ["clean", "safai", "maid", "sofa"],
    "S005": ["carpent", "wood", "furniture", "door"],
    "S006": ["pest", "cockroach", "termite", "keera", "makhi", "fumigat"],
    "S007": ["gp", "general", "physician", "doctor", "consult", "fever", "bukhar", "family doctor", "checkup", "check-up"],
    "S008": ["lab", "blood test", "test at home", "sample", "cbc", "report"],
    "S009": ["physio", "back pain", "exercise therapy", "rehab"],
    "S010": ["dent", "tooth", "daant", "teeth"],
}

AREA_ALIASES = {
    "gulshan": "Gulshan-e-Iqbal", "dha": "DHA", "defence": "DHA", "clifton": "Clifton",
    "north nazimabad": "North Nazimabad", "johar": "Gulistan-e-Johar", "jauhar": "Gulistan-e-Johar",
    "pechs": "PECHS", "fb area": "FB Area", "federal b": "FB Area", "f b area": "FB Area",
    "korangi": "Korangi", "saddar": "Saddar", "malir": "Malir", "lyari": "Lyari", "nazimabad": "Nazimabad",
}


def normalize_area(text: str | None) -> str | None:
    if not text:
        return None
    low = re.sub(r"[^a-z ]", " ", text.lower())
    low = re.sub(r"\s+", " ", low).strip()
    for canon in AREAS:
        if re.sub(r"[^a-z ]", " ", canon.lower()).replace("  ", " ").strip() == low:
            return canon
    for alias in sorted(AREA_ALIASES, key=len, reverse=True):     # longest first: "north nazimabad" before "nazimabad"
        if alias in low:
            return AREA_ALIASES[alias]
    return None


def resolve_service(conn, text: str, scope: str | None) -> dict | None:
    low = f" {text.lower()} "
    for svc in rows(conn, "SELECT * FROM services" + (" WHERE category=?" if scope else ""), (scope,) if scope else ()):
        if svc["name"].lower() in low or any(k in low for k in SERVICE_KEYWORDS.get(svc["id"], [])):
            return svc
    return None


def _service_menu(conn, scope: str | None) -> list[str]:
    q = "SELECT name FROM services" + (" WHERE category=?" if scope else "")
    return [r["name"] for r in rows(conn, q, (scope,) if scope else ())]


def customer_area(conn, customer_id: str) -> str:
    """Area remembered from chat first, otherwise the home area on the customer's profile."""
    home = one(conn, "SELECT area FROM customers WHERE id=?", (customer_id,))["area"]
    return normalize_area(memory.get_memory(customer_id, conn).get("area")) or home


# ------------------------------------------------------------------ search

@register("search_providers",
          "Find verified providers from the Sahulat database for a service in an area, ranked by a trust score built "
          "from ratings, customer reviews and no-show history. Always use this instead of guessing providers.",
          {"type": "object", "properties": {
              "service": {"type": "string", "description": "What is needed, e.g. 'AC repair', 'plumber', 'GP consultation', 'dental check-up'"},
              "area": {"type": "string", "description": "Karachi area. Defaults to the customer's area on file."},
              "max_price": {"type": "number", "description": "Maximum estimated quote in PKR"},
              "min_rating": {"type": "number"},
              "limit": {"type": "integer", "description": "How many results (max 5)"}},
           "required": ["service"]})
def search_providers(ctx: ToolContext, service: str, area: str | None = None, max_price: float | None = None,
                     min_rating: float | None = None, limit: int = 3) -> dict:
    with get_conn() as conn:
        svc = resolve_service(conn, service, ctx.scope)
        if not svc:
            return {"error": f"I could not match '{service}' to a service I can book here.",
                    "available_services": _service_menu(conn, ctx.scope)}
        area_c = normalize_area(area) if area else customer_area(conn, ctx.customer_id)
        if area and not area_c:
            return {"error": f"'{area}' is not in the Sahulat service area.", "served_areas": AREAS}
        sql = ("SELECT p.id AS provider_id, p.name, p.rating, p.experience_years, p.price AS estimated_quote_pkr "
               "FROM providers p JOIN provider_areas pa ON pa.provider_id = p.id "
               "WHERE p.service_id=? AND pa.area=? AND p.verified=1")
        params: list = [svc["id"], area_c]
        if max_price:
            sql += " AND p.price <= ?"; params.append(max_price)
        if min_rating:
            sql += " AND p.rating >= ?"; params.append(min_rating)
        found = rows(conn, sql, tuple(params))

        stats = provider_stats(conn, [f["provider_id"] for f in found])
        for f in found:
            st = stats[f["provider_id"]]
            f["trust_score"] = trust_score(f["rating"], st)
            f["review_count"] = st["review_count"]
            f["review_avg"] = st["review_avg"]
            f["no_show_rate_pct"] = round(st["no_show_rate"] * 100, 1)
        found.sort(key=lambda f: (-f["trust_score"], -f["experience_years"], f["provider_id"]))
        found = found[:max(1, min(int(limit), 5))]

        earliest = (now() + timedelta(minutes=actions.MIN_LEAD_MINUTES)).strftime("%Y-%m-%d %H:%M")
        for f in found:
            nxt = one(conn, "SELECT MIN(slot_date || ' ' || slot_time) AS t FROM availability WHERE provider_id=? AND is_booked=0 "
                            "AND (slot_date || ' ' || slot_time) >= ?", (f["provider_id"], earliest))
            f["next_free_slot"] = nxt["t"] if nxt else None
    if not found:
        return _no_match(svc, area_c, bool(max_price or min_rating))
    memory.set_state(ctx.session_id, "last_search", [
        {"provider_id": f["provider_id"], "name": f["name"], "quote": f["estimated_quote_pkr"]} for f in found])
    return {"service": svc["name"], "area": area_c, "price_range_pkr": [svc["min_price"], svc["max_price"]],
            "note": "estimated_quote_pkr is an estimate; the provider confirms the final quote. "
                    "Providers are sorted best first by trust_score.",
            "providers": found}


def _no_match(svc: dict, area: str, filtered: bool) -> dict:
    """Say honestly why nothing was found and where the service IS covered, instead of leaving the agent to guess."""
    with get_conn() as conn:
        coverage = rows(conn, "SELECT pa.area AS area, COUNT(*) AS providers FROM providers p "
                              "JOIN provider_areas pa ON pa.provider_id = p.id "
                              "WHERE p.service_id=? AND p.verified=1 GROUP BY pa.area", (svc["id"],))
    here = next((c["providers"] for c in coverage if c["area"] == area), 0)
    if here and filtered:
        return {"service": svc["name"], "area": area, "providers": [],
                "note": f"{here} verified provider(s) serve {area} but none match the price or rating limit. Offer to relax it."}
    return {"service": svc["name"], "area": area, "providers": [],
            "note": f"No verified {svc['name']} provider serves {area} yet. A provider can only take jobs in areas they serve, "
                    "so do not book one for this area. Tell the customer plainly. If the job address is somewhere else, "
                    "search again with that area. Areas that do have providers are listed, nearest first.",
            "areas_with_providers": order_by_nearness(area, coverage)}


@register("check_availability",
          "List free time slots for one provider. Optionally restrict to one date (YYYY-MM-DD).",
          {"type": "object", "properties": {
              "provider_id": {"type": "string"},
              "date": {"type": "string", "description": "YYYY-MM-DD, optional"}},
           "required": ["provider_id"]})
def check_availability(ctx: ToolContext, provider_id: str, date: str | None = None) -> dict:
    earliest = now() + timedelta(minutes=actions.MIN_LEAD_MINUTES)
    with get_conn() as conn:
        p = one(conn, "SELECT id, name, category, price FROM providers WHERE id=?", (provider_id,))
        if not p or (ctx.scope and p["category"] != ctx.scope):
            return {"error": "Unknown provider id for this service type."}
        sql = ("SELECT id AS slot_id, slot_date AS date, slot_time AS time FROM availability "
               "WHERE provider_id=? AND is_booked=0 AND (slot_date || ' ' || slot_time) >= ?")
        params: list = [provider_id, earliest.strftime("%Y-%m-%d %H:%M")]
        if date:
            try:
                slot_dt(date, "00:00")
            except ValueError:
                return {"error": "Date must be in YYYY-MM-DD format."}
            sql += " AND slot_date=?"; params.append(date)
        sql += " ORDER BY slot_date, slot_time LIMIT 8"
        slots = rows(conn, sql, tuple(params))
    if not slots:
        return {"provider": p["name"], "slots": [],
                "note": "No free slots" + (f" on {date}" if date else "") + ". Offer another date or another provider."}
    memory.set_state(ctx.session_id, "last_slots", {"provider_id": provider_id, "slots": slots})
    return {"provider": p["name"], "price": p["price"], "slots": slots}


@register("get_provider_reviews",
          "Show what past customers said about one provider: average, number of reviews, star breakdown and recent comments. "
          "Use when the customer asks if a provider is good or reliable.",
          {"type": "object", "properties": {
              "provider_id": {"type": "string"},
              "limit": {"type": "integer", "description": "How many recent comments (max 5)"}},
           "required": ["provider_id"]})
def get_provider_reviews(ctx: ToolContext, provider_id: str, limit: int = 3) -> dict:
    with get_conn() as conn:
        p = one(conn, "SELECT id, name, category, rating FROM providers WHERE id=?", (provider_id,))
        if not p or (ctx.scope and p["category"] != ctx.scope):
            return {"error": "Unknown provider id for this service type."}
        st = provider_stats(conn, [provider_id])[provider_id]
        dist = rows(conn, "SELECT rating, COUNT(*) AS n FROM reviews WHERE provider_id=? GROUP BY rating ORDER BY rating DESC",
                    (provider_id,))
        recent = rows(conn, "SELECT rating, comment, reviewed_at FROM reviews WHERE provider_id=? "
                            "ORDER BY reviewed_at DESC LIMIT ?", (provider_id, max(1, min(int(limit), 5))))
    return {"provider": p["name"], "profile_rating": p["rating"], "review_count": st["review_count"],
            "review_avg": st["review_avg"], "no_show_rate_pct": round(st["no_show_rate"] * 100, 1),
            "stars": {str(d["rating"]): d["n"] for d in dist},
            "recent_comments": [{"rating": r["rating"], "comment": mask_pii(r["comment"]), "date": r["reviewed_at"]} for r in recent]}
