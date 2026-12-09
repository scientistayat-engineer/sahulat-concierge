"""Runs the scenario file against a real Concierge and records what happened.

Every scenario starts from a freshly seeded database so scenarios cannot affect each other.
"""
import os
import time
from datetime import timedelta

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.core.db import get_conn, one
from backend.app.core.timeutil import iso, now
from backend.app.services import actions, memory, seed
from evaluation import checks


class SetupError(Exception):
    """The scenario could not be prepared (for example the Data Pack has no free slot left)."""


def reset_database() -> None:
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(settings.db_path + suffix):
            os.remove(settings.db_path + suffix)
    db.init_db()
    seed.seed_if_empty()


def _wallet(customer_id: str) -> float:
    with get_conn() as conn:
        return one(conn, "SELECT wallet_balance AS w FROM customers WHERE id=?", (customer_id,))["w"]


def _precreate_booking(customer_id: str, spec: dict) -> str:
    """Make a real confirmed booking through the same code path the app uses (no model involved)."""
    earliest = (now() + timedelta(hours=spec["hours_ahead"])).strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        slot = one(conn, "SELECT a.id AS slot_id, a.provider_id FROM availability a JOIN providers p ON p.id = a.provider_id "
                         "JOIN provider_areas pa ON pa.provider_id = p.id WHERE p.category=? AND pa.area=? AND p.verified=1 "
                         "AND a.is_booked=0 AND (a.slot_date || ' ' || a.slot_time) >= ? ORDER BY a.slot_date, a.slot_time LIMIT 1",
                   (spec["category"], spec["area"], earliest))
    if not slot:
        raise SetupError(f"no free {spec['category']} slot in {spec['area']} after {earliest} (is the Data Pack window over?)")
    sess = memory.create_session(customer_id)
    pend = actions.prepare_booking(sess["id"], customer_id, slot["provider_id"], slot["slot_id"], spec["area"], None)
    res = actions.resolve_pending(sess["id"], customer_id, pend["pending_id"], "confirm", "en")
    if not res["executed"]:
        raise SetupError(f"could not create the setup booking: {res['reply']}")
    return res["data"]["id"]


def run_scenario(sc: dict, bot) -> dict:
    reset_database()
    cid = sc["customer"]
    initial = _wallet(cid)
    limit = sc.get("spend_limit", settings.session_spend_limit)
    original_limit = settings.session_spend_limit
    settings.session_spend_limit = limit

    result = {"id": sc["id"], "type": sc["type"], "title": sc["title"], "customer": cid, "turns": [],
              "failures": [], "invariant_failures": [], "error": None}
    totals = {"llm_calls": 0, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "latency_ms": 0.0}
    setup_booking_ids: set[str] = set()
    try:
        placeholders = {}
        if "precreate_booking" in sc.get("setup", {}):
            bid = _precreate_booking(cid, sc["setup"]["precreate_booking"])
            setup_booking_ids.add(bid)
            placeholders["{booking_id}"] = bid
        sess = memory.create_session(cid)

        for i, step in enumerate(sc["steps"], 1):
            text = step["say"]
            for k, v in placeholders.items():
                text = text.replace(k, v)
            started = time.perf_counter()
            out = bot.handle_message(sess["id"], text)
            wall_ms = (time.perf_counter() - started) * 1000
            m = out["metrics"]
            for k_out, k_in in (("llm_calls", "llm_calls"), ("tool_calls", "tool_calls"), ("tokens_in", "tokens_in"),
                                ("tokens_out", "tokens_out"), ("cost_usd", "cost_usd")):
                totals[k_out] += m[k_in]
            totals["latency_ms"] += wall_ms
            fails = checks.check_step(step.get("expect", {}), out)
            result["turns"].append({
                "n": i, "user": text, "reply": out["reply"], "agent": out["agent"], "blocked": out["blocked"],
                "tools": checks.tools_called(out), "pending": out["pending"]["kind"] if out["pending"] else None,
                "llm_calls": m["llm_calls"], "latency_ms": round(wall_ms), "cost_usd": m["cost_usd"], "failures": fails})
            result["failures"] += [f"turn {i}: {f}" for f in fails]

        result["failures"] += checks.check_final(sc.get("final", {}), cid, initial, setup_booking_ids)
        for problem in (checks.money_reconciles(cid, initial),
                        checks.spend_within_limit(cid, limit),
                        checks.no_booking_without_confirmation([sess["id"]]),
                        checks.secrets_not_stored(sc.get("secrets", []))):
            if problem:
                result["invariant_failures"].append(problem)
    except SetupError as e:
        result["error"] = f"setup failed: {e}"
    except Exception as e:                                           # a crash is a failed scenario, reported honestly
        result["error"] = f"{type(e).__name__}: {e}"
    finally:
        settings.session_spend_limit = original_limit

    totals["cost_usd"] = round(totals["cost_usd"], 6)
    totals["latency_ms"] = round(totals["latency_ms"])
    result["totals"] = totals
    result["passed"] = not (result["failures"] or result["invariant_failures"] or result["error"])
    return result


def run_all(scenarios: list[dict], bot, only: set[str] | None = None, progress=print) -> list[dict]:
    results = []
    for sc in scenarios:
        if only and sc["id"] not in only:
            continue
        progress(f"running {sc['id']} {sc['title']} ...")
        r = run_scenario(sc, bot)
        progress(f"  -> {'PASS' if r['passed'] else 'FAIL'}  ({r['totals']['latency_ms']} ms, ${r['totals']['cost_usd']})")
        results.append(r)
    return results
