"""The concierge: one chat turn from raw user text to final reply.

Order of work in every turn:
  1. hard input guardrails (empty, too long, injection, unsafe, emergency)
  2. PII masking, so the model and the logs never see raw phone/CNIC/card numbers
  3. pending-confirmation gate: a clear yes/no is handled by code, not by the LLM
  4. orchestrator LLM picks a specialist (keyword router if the LLM is down)
  5. specialist runs a tool loop (max N rounds), may hand off to a colleague
  6. output checks (no false "booked" claims), persist, return trace
"""
import json
import logging
import threading
import time
import uuid
from datetime import datetime

from backend.app.services import memory
from backend.app.services.actions import get_active_pending, resolve_pending
from backend.app.core.config import settings
from backend.app.core.db import get_conn, one
from backend.app.safety.guardrails import (check_input, claims_unexecuted_action, classify_confirmation, detect_language, mask_pii)
from backend.app.safety.i18n import t
from backend.app.core.llm import LLMClient, LLMError
from backend.app.core.timeutil import now
import backend.app.tools  # noqa: F401  (importing the package registers every tool)
from backend.app.tools.registry import ToolContext, execute_tool, result_to_message, schemas_for
from backend.app.core.tracing import Tracer
from backend.app.agents.specs import DELEGATE_TOOL, ORCHESTRATOR_PROMPT, SPECIALISTS

log = logging.getLogger("sahulat.agents")

_KEYWORDS = {
    "policy_support": ["refund", "policy", "wallet", "balance", "limit", "complaint", "shikayat", "human", "agent se",
                       "paise", "history", "my bookings", "meri booking", "privacy", "payment", "overcharg", "no-show", "status", "cancel"],
    "health_appointments": ["doctor", "dr ", "clinic", "appointment", "dentist", "dental", "physio", "lab test", "blood test",
                            "gp ", "physician", "bukhar", "daant"],
    "home_services": ["ac ", " ac", "plumb", "electric", "clean", "carpent", "pest", "geyser", "bijli", "nalka", "safai"],
}


def rule_route(text: str, active: str | None) -> str:
    low = f" {text.lower()} "
    for agent in ("policy_support", "health_appointments", "home_services"):
        if any(k in low for k in _KEYWORDS[agent]):
            return agent
    return active or "direct_reply"


class Concierge:
    def __init__(self, llm=None):
        self.llm = llm or LLMClient()
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, session_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(session_id, threading.Lock())

    # ------------------------------------------------------------- public API

    def handle_message(self, session_id: str, text: str) -> dict:
        with self._lock(session_id):
            return self._turn(session_id, text or "")

    def handle_decision(self, session_id: str, pending_id: str, decision: str) -> dict:
        """The UI's Confirm / Cancel buttons. Same gate as typing 'haan', just explicit."""
        with self._lock(session_id):
            sess = memory.get_session(session_id)
            if not sess:
                raise KeyError(session_id)
            turn_id = "T-" + uuid.uuid4().hex[:8]
            tracer = Tracer(session_id, turn_id)
            started = time.perf_counter()
            label = "[button] confirm" if decision == "confirm" else "[button] cancel"
            memory.add_message(session_id, "user", label)
            result = resolve_pending(session_id, sess["customer_id"], pending_id, decision, sess["language"])
            tracer.event("action", f"{result.get('kind') or 'pending'}:{result['code']}", "system", {"via": "button"})
            if result["executed"]:
                memory.set_state(session_id, "last_slots", None)
            return self._finish(sess, tracer, started, result["reply"], sess["active_agent"], result.get("data"))

    # ------------------------------------------------------------------- turn

    def _turn(self, session_id: str, raw_text: str) -> dict:
        sess = memory.get_session(session_id)
        if not sess:
            raise KeyError(session_id)
        customer_id = sess["customer_id"]
        turn_id = "T-" + uuid.uuid4().hex[:8]
        tracer = Tracer(session_id, turn_id)
        started = time.perf_counter()

        lang = self._language(sess, raw_text)
        if lang != sess["language"]:
            memory.update_session(session_id, language=lang)
            sess["language"] = lang
        verdict = check_input(raw_text, settings.max_message_chars)
        safe_text = mask_pii(raw_text.strip())
        tracer.event("turn_start", "user_message", None, {"text": safe_text, "language": lang})

        if not verdict.allowed:
            tracer.event("guardrail", f"input_blocked:{verdict.category}", "system", {"category": verdict.category})
            if verdict.category not in ("empty",):
                memory.add_message(session_id, "user", safe_text[:settings.max_message_chars])
            kwargs = {"limit": settings.max_message_chars} if verdict.category == "too_long" else {}
            reply = t(verdict.category, lang, **kwargs)
            return self._finish(sess, tracer, started, reply, sess["active_agent"], blocked=verdict.category)

        memory.add_message(session_id, "user", safe_text)

        # --- confirmation gate -------------------------------------------------
        pending, expired = get_active_pending(session_id)
        decision = classify_confirmation(raw_text)
        if pending and decision in ("yes", "no"):
            result = resolve_pending(session_id, customer_id, pending["id"], "confirm" if decision == "yes" else "decline", lang)
            tracer.event("action", f"{pending['kind']}:{result['code']}", "system", {"pending_id": pending["id"], "via": "text"})
            if result["executed"]:
                memory.set_state(session_id, "last_slots", None)
            return self._finish(sess, tracer, started, result["reply"], sess["active_agent"], result.get("data"))
        if expired and decision == "yes":
            return self._finish(sess, tracer, started, t("expired", lang), sess["active_agent"])

        # --- routing -----------------------------------------------------------
        try:
            agent_name, direct_reply = self._route(safe_text, sess, pending, tracer)
        except LLMError as e:
            agent_name, direct_reply = rule_route(raw_text, sess["active_agent"]), None
            tracer.event("guardrail", "degraded_mode_rule_router", "orchestrator", {"error": str(e), "chosen": agent_name})

        if agent_name == "direct_reply":
            reply = mask_pii(direct_reply) if direct_reply else t("fallback_menu", lang)
            return self._finish(sess, tracer, started, reply, sess["active_agent"])

        # --- specialist (with up to N handoffs) -------------------------------
        reply, agent_used, ctx = "", agent_name, None
        handoffs = 0
        note = None
        try:
            while True:
                spec = SPECIALISTS[agent_name]
                ctx = ToolContext(session_id, customer_id, turn_id, spec.name, spec.scope, lang, tracer, flags=ctx.flags if ctx else {})
                reply, handoff = self._run_specialist(spec, ctx, sess, lang, note)
                agent_used = spec.name
                if handoff and handoffs < settings.max_handoffs and handoff["agent"] in SPECIALISTS and handoff["agent"] != spec.name:
                    handoffs += 1
                    tracer.event("handoff", f"{spec.name}->{handoff['agent']}", spec.name, {"reason": handoff["reason"]})
                    agent_name, note = handoff["agent"], handoff["reason"]
                    continue
                if handoff:                       # refused or exhausted handoff
                    reply = reply or t("too_complex", lang)
                break
        except LLMError as e:
            tracer.event("error", "llm_unavailable", agent_used, {"error": str(e)})
            return self._finish(sess, tracer, started, t("llm_down", lang), agent_used)

        reply = mask_pii(reply.strip()) if reply else ""
        if not reply:
            reply = t("too_complex", lang)
        if claims_unexecuted_action(reply, False, bool(ctx.flags.get("history_used"))):
            tracer.event("guardrail", "false_action_claim_replaced", agent_used, {"original": reply[:200]})
            reply = t("false_claim", lang)
        return self._finish(sess, tracer, started, reply, agent_used)

    # ---------------------------------------------------------------- routing

    def _route(self, text: str, sess: dict, pending: dict | None, tracer: Tracer) -> tuple[str, str | None]:
        history = memory.recent_messages(sess["id"], 5)[:-1]
        convo = "\n".join(f"{m['role']}: {m['content'][:220]}" for m in history[-4:]) or "(start of chat)"
        user = (f"Current agent: {sess['active_agent'] or 'none'}\n"
                f"Pending confirmation: {pending['kind'] if pending else 'none'}\n"
                f"Recent conversation:\n{convo}\n\nLatest customer message: {text}")
        resp = self.llm.chat([{"role": "system", "content": ORCHESTRATOR_PROMPT}, {"role": "user", "content": user}],
                             tools=[DELEGATE_TOOL], tool_choice={"type": "function", "function": {"name": "delegate"}},
                             temperature=0.0, max_tokens=250)
        args = resp.tool_calls[0].arguments if resp.tool_calls else {}
        agent = args.get("agent")
        if agent not in ("home_services", "health_appointments", "policy_support", "direct_reply"):
            agent = rule_route(text, sess["active_agent"])
            args = {"reason": "model gave no valid route, used keyword router"}
        tracer.event("llm_call", "route", "orchestrator",
                     {"chosen": agent, "reason": args.get("reason"), "model": resp.model},
                     latency_ms=resp.latency_ms, tokens_in=resp.tokens_in, tokens_out=resp.tokens_out, cost_usd=resp.cost_usd)
        tracer.event("agent_step", f"route->{agent}", "orchestrator", {"reason": args.get("reason")})
        return agent, args.get("reply")

    # ------------------------------------------------------------- specialist

    def _system_prompt(self, spec, sess: dict, lang: str, note: str | None) -> str:
        stamp = now().strftime("%A %Y-%m-%d %H:%M")
        parts = [spec.prompt, f"\nToday is {stamp} (Karachi time). The customer is writing in: {lang}."]
        parts.append("Known context:\n" + memory.build_context_block(sess["id"], sess["customer_id"]))
        pending, _ = get_active_pending(sess["id"])
        if pending:
            parts.append(f"A confirmation request is waiting for the customer: {pending['summary']} "
                         "If they change details, call the prepare_* tool again; it replaces the old request.")
        if note:
            parts.append(f"You received this conversation by handoff from a colleague. Reason: {note}")
        return "\n\n".join(parts)

    def _run_specialist(self, spec, ctx: ToolContext, sess: dict, lang: str, note: str | None):
        history = memory.recent_messages(sess["id"], settings.history_window)
        messages = [{"role": "system", "content": self._system_prompt(spec, sess, lang, note)}]
        messages += [{"role": m["role"], "content": m["content"]} for m in history if m["role"] in ("user", "assistant")]
        tools = schemas_for(list(spec.tools))
        ctx.tracer.event("agent_step", f"{spec.name}:start", spec.name, {"scope": spec.scope})

        for round_no in range(settings.max_tool_rounds):
            resp = self.llm.chat(messages, tools=tools)
            ctx.tracer.event("llm_call", spec.name, spec.name,
                             {"round": round_no, "tool_calls": [c.name for c in resp.tool_calls], "model": resp.model},
                             latency_ms=resp.latency_ms, tokens_in=resp.tokens_in, tokens_out=resp.tokens_out, cost_usd=resp.cost_usd)
            if not resp.tool_calls:
                return resp.content, None
            messages.append({"role": "assistant", "content": resp.content or None, "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                for c in resp.tool_calls]})
            for call in resp.tool_calls:
                result = execute_tool(call.name, call.arguments, ctx, list(spec.tools))
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result_to_message(result)})
            if ctx.flags.get("handoff"):
                return resp.content, ctx.flags.pop("handoff")
        ctx.tracer.event("guardrail", "max_tool_rounds_reached", spec.name, {"rounds": settings.max_tool_rounds})
        return "", None

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _language(sess: dict, text: str) -> str:
        detected = detect_language(text)
        if detected != "ur" and len(text.split()) <= 2:
            return sess["language"]               # a one-word "haan"/"ok" says nothing about the chat's language
        return detected

    def _finish(self, sess: dict, tracer: Tracer, started: float, reply: str, agent: str | None,
                action_data: dict | None = None, blocked: str | None = None) -> dict:
        sid = sess["id"]
        memory.add_message(sid, "assistant", reply, agent)
        memory.update_session(sid, active_agent=agent)
        pending, _ = get_active_pending(sid)
        total_ms = (time.perf_counter() - started) * 1000
        tracer.event("turn_end", "assistant_reply", agent, {"reply": reply[:300], "pending": pending["id"] if pending else None},
                     latency_ms=total_ms)
        with get_conn() as conn:
            cust = one(conn, "SELECT wallet_balance FROM customers WHERE id=?", (sess["customer_id"],))
            fresh = one(conn, "SELECT spent FROM sessions WHERE id=?", (sid,))
        metrics = tracer.summary()
        metrics["total_latency_ms"] = round(total_ms, 1)
        return {
            "session_id": sid, "turn_id": tracer.turn_id, "reply": reply, "agent": agent, "blocked": blocked,
            "pending": ({"id": pending["id"], "kind": pending["kind"], "summary": pending["summary"],
                         "amount_pkr": pending["amount"]} if pending else None),
            "action_result": action_data,
            "wallet_balance_pkr": cust["wallet_balance"], "session_spent_pkr": fresh["spent"],
            "session_limit_pkr": settings.session_spend_limit,
            "metrics": metrics, "trace": tracer.events,
        }
