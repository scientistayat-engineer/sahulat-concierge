"""Thin client for any OpenAI-compatible chat API (Groq by default, Gemini optional).

Handles retries, tool-call parsing, and token/cost/latency accounting so the
rest of the code never touches HTTP.
"""
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field

import requests

from backend.app.core.config import price_for, settings

log = logging.getLogger("sahulat.llm")


class LLMError(Exception):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    model: str = ""
    raw_message: dict = field(default_factory=dict)


class LLMClient:
    def __init__(self):
        self.url = settings.llm_base_url.rstrip("/") + "/chat/completions"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, tool_choice: str | dict | None = None,
             temperature: float = 0.2, max_tokens: int = 700) -> LLMResponse:
        """Try the main model; if it keeps failing, retry once on the fallback model."""
        if not settings.llm_api_key:
            raise LLMError("No LLM API key configured. Put GROQ_API_KEY (or GEMINI_API_KEY) in .env")
        try:
            return self._call(settings.llm_model, messages, tools, tool_choice, temperature, max_tokens)
        except LLMError as first:
            fallback = settings.llm_fallback_model
            if not fallback or fallback == settings.llm_model:
                raise
            log.warning(f"{settings.llm_model} failed ({first}), switching to {fallback}")
            return self._call(fallback, messages, tools, tool_choice, temperature, max_tokens)

    def _call(self, model: str, messages: list[dict], tools, tool_choice, temperature: float, max_tokens: int) -> LLMResponse:
        body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice or "auto"
        headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}

        last_err = "unknown"
        for attempt in range(6):
            started = time.perf_counter()
            try:
                r = requests.post(self.url, headers=headers, json=body, timeout=settings.llm_timeout)
            except requests.RequestException as e:
                last_err = f"network error: {type(e).__name__}"
                log.warning(f"{model}: {last_err}, retrying (attempt {attempt + 1}/6)")
                time.sleep(0.6 * (attempt + 1))
                continue
            latency = (time.perf_counter() - started) * 1000
            if r.status_code == 429 or r.status_code >= 500:
                last_err = f"HTTP {r.status_code}"
                wait = self._retry_after(r) if r.status_code == 429 else 1.0 * (attempt + 1)
                log.warning(f"{model}: {last_err}, waiting {wait:.0f}s before retry {attempt + 1}/6 - {r.text[:120]}")
                time.sleep(wait)
                continue
            if r.status_code == 400 and "tool_use_failed" in r.text and attempt < 2:
                last_err = "model produced a malformed tool call"      # happens occasionally, a retry usually fixes it
                continue
            if r.status_code != 200:
                raise LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
            return self._parse(r.json(), latency, model)
        raise LLMError(f"LLM request failed after retries ({last_err})")

    @staticmethod
    def _retry_after(r) -> float:
        """Seconds to wait after a 429: the server's Retry-After header, else 'try again in 4.5s' from the message.

        Capped by LLM_MAX_RETRY_WAIT (default 15 s, so the live UI never hangs; raise it to 60 for evaluations).
        """
        cap = float(os.getenv("LLM_MAX_RETRY_WAIT", "15"))
        wait = None
        try:
            wait = float(r.headers.get("retry-after", ""))
        except (TypeError, ValueError):
            m = re.search(r"try again in (?:(\d+)m)?([0-9.]+)s", r.text or "")
            if m:
                wait = int(m.group(1) or 0) * 60 + float(m.group(2))
        if wait is None:
            wait = 3.0
        return min(max(wait, 1.0) + 0.5, cap)

    @staticmethod
    def _parse(data: dict, latency_ms: float, model: str = "") -> LLMResponse:
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError):
            raise LLMError("unexpected response shape from LLM")
        calls = []
        for tc in msg.get("tool_calls") or []:
            raw = tc["function"].get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(tc.get("id") or f"call_{len(calls)}", tc["function"]["name"], args))
        usage = data.get("usage") or {}
        t_in, t_out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        price_in, price_out = price_for(model or settings.llm_model)
        cost = t_in * price_in / 1e6 + t_out * price_out / 1e6
        return LLMResponse(content=(msg.get("content") or "").strip(), tool_calls=calls, tokens_in=t_in, tokens_out=t_out,
                           latency_ms=latency_ms, cost_usd=cost, model=data.get("model", model or settings.llm_model), raw_message=msg)
