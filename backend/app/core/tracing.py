"""Step-by-step tracing for every agent action and tool call.

Each event goes to three places: the traces table (shown in the UI), the
JSON log file, and an in-memory list returned with the API response. All
payloads are masked before they are stored anywhere.
"""
import logging

from backend.app.core.db import dumps, get_conn
from backend.app.safety.guardrails import mask_obj
from backend.app.core.timeutil import iso, now

log = logging.getLogger("sahulat.trace")


class Tracer:
    def __init__(self, session_id: str, turn_id: str):
        self.session_id = session_id
        self.turn_id = turn_id
        self.events: list[dict] = []
        self._seq = 0

    def event(self, kind: str, name: str, agent: str | None = None, data: dict | None = None,
              latency_ms: float | None = None, tokens_in: int = 0, tokens_out: int = 0,
              cost_usd: float = 0.0) -> dict:
        self._seq += 1
        safe = mask_obj(data or {})
        ev = {
            "seq": self._seq, "ts": iso(now()), "kind": kind, "agent": agent, "name": name, "data": safe,
            "latency_ms": round(latency_ms, 1) if latency_ms is not None else None,
            "tokens_in": tokens_in, "tokens_out": tokens_out, "cost_usd": round(cost_usd, 6),
        }
        self.events.append(ev)
        try:
            with get_conn() as conn:
                conn.execute(
                    "INSERT INTO traces (session_id, turn_id, seq, ts, kind, agent, name, data, latency_ms,"
                    " tokens_in, tokens_out, cost_usd) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (self.session_id, self.turn_id, ev["seq"], ev["ts"], kind, agent, name, dumps(safe),
                     ev["latency_ms"], tokens_in, tokens_out, ev["cost_usd"]),
                )
        except Exception:                                  # tracing must never break a chat turn
            log.exception("failed to persist trace event")
        level = logging.WARNING if kind in ("guardrail", "error") else logging.INFO
        log.log(level, f"{kind}:{name}", extra={"extra_data": {
            "session": self.session_id, "turn": self.turn_id, "agent": agent, "kind": kind,
            "latency_ms": ev["latency_ms"], "data": safe}})
        return ev

    def summary(self) -> dict:
        llm = [e for e in self.events if e["kind"] == "llm_call"]
        tools = [e for e in self.events if e["kind"] == "tool_call"]
        return {
            "llm_calls": len(llm),
            "tool_calls": len(tools),
            "tokens_in": sum(e["tokens_in"] for e in llm),
            "tokens_out": sum(e["tokens_out"] for e in llm),
            "cost_usd": round(sum(e["cost_usd"] for e in llm), 6),
            "llm_latency_ms": round(sum(e["latency_ms"] or 0 for e in llm), 1),
        }
