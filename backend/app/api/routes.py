"""HTTP routes. Thin on purpose: all logic lives in services/ and agents/."""
import json

from fastapi import APIRouter, HTTPException, Query, Request

from backend.app.api.schemas import ChatIn, DecisionIn, SessionIn
from backend.app.core import cloudstate
from backend.app.core.config import ROOT, settings
from backend.app.core.db import get_conn, one, rows
from backend.app.core.logging_setup import log_tail
from backend.app.services import insights, memory, triage
from backend.app.services.actions import get_active_pending
from backend.app.services.provider_insights import provider_stats, trust_score
from backend.app.services.seed import DEMO_WALLETS

router = APIRouter(prefix="/api")


def _concierge(request: Request):
    return request.app.state.concierge


def _need_session(session_id: str) -> dict:
    s = memory.get_session(session_id)
    if not s:
        raise HTTPException(404, "Unknown session")
    return s


# ------------------------------------------------------------------ system

@router.get("/health")
def health():
    return {"status": "ok", "model": settings.llm_model, "llm_key_configured": bool(settings.llm_api_key),
            "session_spend_limit_pkr": settings.session_spend_limit}


@router.get("/logs")
def logs(lines: int = Query(60, le=300)):
    return {"lines": log_tail(lines)}


@router.get("/metrics")
def metrics():
    """Cost and latency, aggregated from the trace table (feeds the per-scenario report)."""
    with get_conn() as conn:
        per_agent = rows(conn, "SELECT agent, COUNT(*) AS llm_calls, ROUND(AVG(latency_ms),1) AS avg_latency_ms, "
                               "SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out, ROUND(SUM(cost_usd),5) AS cost_usd "
                               "FROM traces WHERE kind='llm_call' GROUP BY agent")
        tools = rows(conn, "SELECT name, COUNT(*) AS calls, ROUND(AVG(latency_ms),2) AS avg_latency_ms "
                           "FROM traces WHERE kind='tool_call' GROUP BY name ORDER BY calls DESC")
        turns = one(conn, "SELECT COUNT(*) AS turns, ROUND(AVG(latency_ms),1) AS avg_turn_latency_ms, "
                          "ROUND(MAX(latency_ms),1) AS max_turn_latency_ms FROM traces WHERE kind='turn_end'")
        blocked = rows(conn, "SELECT name, COUNT(*) AS n FROM traces WHERE kind='guardrail' GROUP BY name ORDER BY n DESC")
        total = one(conn, "SELECT ROUND(SUM(cost_usd),5) AS total_cost_usd FROM traces WHERE kind='llm_call'")
    return {"per_agent": per_agent, "tools": tools, "turns": turns, "guardrail_events": blocked, **total}


@router.get("/eval/latest")
def eval_latest():
    """Newest report written by `python -m evaluation.run_eval` (feeds the Insights tab)."""
    files = sorted((ROOT / "evaluation" / "reports").glob("eval_*.json"))
    if not files:
        return {"available": False}
    return {"available": True, "file": files[-1].name, **json.loads(files[-1].read_text(encoding="utf-8"))}


@router.get("/insights/overview")
def insights_overview():
    return insights.overview()


# ----------------------------------------------------------------- customers

@router.get("/customers")
def customers():
    with get_conn() as conn:
        first_urdu = one(conn, "SELECT id FROM customers WHERE language='ur' ORDER BY id LIMIT 1")["id"]
        demo = tuple(DEMO_WALLETS) + (first_urdu,)
        marks = ",".join("?" * len(demo))
        return rows(conn, f"SELECT id, name, area, language, wallet_balance FROM customers WHERE id IN ({marks}) ORDER BY id", demo)


@router.get("/customers/{customer_id}/bookings")
def bookings(customer_id: str):
    with cloudstate.synced(customer_id, write=False), get_conn() as conn:
        return rows(conn, "SELECT * FROM bookings WHERE customer_id=? ORDER BY created_at DESC", (customer_id,))


@router.get("/customers/{customer_id}/wallet")
def wallet(customer_id: str):
    with cloudstate.synced(customer_id, write=False), get_conn() as conn:
        c = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (customer_id,))
        if not c:
            raise HTTPException(404, "Unknown customer")
        return {"balance": c["wallet_balance"],
                "ledger": rows(conn, "SELECT * FROM wallet_ledger WHERE customer_id=? ORDER BY id DESC LIMIT 30", (customer_id,))}


@router.get("/customers/{customer_id}/memory")
def customer_memory(customer_id: str):
    with cloudstate.synced(customer_id, write=False):
        return memory.get_memory(customer_id)


# ----------------------------------------------------------------- providers

@router.get("/providers/{provider_id}")
def provider_profile(provider_id: str):
    with get_conn() as conn:
        p = one(conn, "SELECT p.id, p.name, p.rating, p.experience_years, p.price AS estimated_quote_pkr, p.verified, "
                      "s.name AS service FROM providers p JOIN services s ON s.id = p.service_id WHERE p.id=?", (provider_id,))
        if not p:
            raise HTTPException(404, "Unknown provider")
        st = provider_stats(conn, [provider_id])[provider_id]
        p["areas"] = [r["area"] for r in rows(conn, "SELECT area FROM provider_areas WHERE provider_id=? ORDER BY area", (provider_id,))]
        p["reviews"] = rows(conn, "SELECT rating, comment, reviewed_at FROM reviews WHERE provider_id=? ORDER BY reviewed_at DESC LIMIT 5",
                            (provider_id,))
    return {**p, "review_count": st["review_count"], "review_avg": st["review_avg"],
            "no_show_rate_pct": round(st["no_show_rate"] * 100, 1), "trust_score": trust_score(p["rating"], st)}


# ------------------------------------------------------------- chat sessions

@router.post("/sessions")
def new_session(body: SessionIn):
    with cloudstate.synced(body.customer_id):
        try:
            s = memory.create_session(body.customer_id)
        except KeyError:
            raise HTTPException(404, "Unknown customer")
    return {"session_id": s["id"], "customer_id": s["customer_id"], "language": s["language"]}


@router.post("/chat")
def chat(body: ChatIn, request: Request):
    with cloudstate.synced(cloudstate.customer_of_session(body.session_id)):
        _need_session(body.session_id)
        return _concierge(request).handle_message(body.session_id, body.message)


@router.post("/confirm")
def confirm(body: DecisionIn, request: Request):
    with cloudstate.synced(cloudstate.customer_of_session(body.session_id)):
        _need_session(body.session_id)
        return _concierge(request).handle_decision(body.session_id, body.pending_id, body.decision)


@router.get("/sessions/{session_id}")
def session_info(session_id: str):
    cloudstate.pull(cloudstate.customer_of_session(session_id))
    s = _need_session(session_id)
    with get_conn() as conn:
        cust = one(conn, "SELECT id, name, area, wallet_balance FROM customers WHERE id=?", (s["customer_id"],))
    pending, _ = get_active_pending(session_id)
    return {"session": s, "customer": cust, "memory": memory.get_memory(s["customer_id"]),
            "pending": pending, "session_limit_pkr": settings.session_spend_limit}


@router.get("/sessions/{session_id}/messages")
def session_messages(session_id: str, limit: int = Query(50, le=200)):
    cloudstate.pull(cloudstate.customer_of_session(session_id))
    _need_session(session_id)
    return memory.recent_messages(session_id, limit)


@router.get("/sessions/{session_id}/traces")
def session_traces(session_id: str, turn_id: str | None = None, limit: int = Query(300, le=1000)):
    cloudstate.pull(cloudstate.customer_of_session(session_id))
    _need_session(session_id)
    sql = "SELECT * FROM traces WHERE session_id=?"
    params: list = [session_id]
    if turn_id:
        sql += " AND turn_id=?"; params.append(turn_id)
    sql += " ORDER BY id DESC LIMIT ?"; params.append(limit)
    with get_conn() as conn:
        return list(reversed(rows(conn, sql, tuple(params))))


# ---------------------------------------------------- human support (stretch)

@router.get("/handoffs")
def handoffs():
    with get_conn() as conn:
        return rows(conn, "SELECT * FROM handoffs ORDER BY created_at DESC LIMIT 50")


@router.get("/support-requests")
def support_requests():
    return triage.list_requests()


@router.post("/support-requests/{request_id}/triage")
def triage_support_request(request_id: str, request: Request):
    try:
        return triage.triage_request(_concierge(request), request_id)
    except KeyError:
        raise HTTPException(404, "Unknown support request")
