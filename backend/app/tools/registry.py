"""Tool registry: schemas the LLM sees, argument validation, safe execution."""
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from backend.app.services.actions import ActionError
from backend.app.safety.guardrails import GuardrailViolation
from backend.app.core.tracing import Tracer

log = logging.getLogger("sahulat.tools")


@dataclass
class ToolContext:
    session_id: str
    customer_id: str          # set by the server from the session, never by the model
    turn_id: str
    agent: str
    scope: str | None         # 'home', 'health' or None (all categories)
    language: str
    tracer: Tracer
    flags: dict = field(default_factory=dict)   # e.g. {"history_used": True}


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable


REGISTRY: dict[str, Tool] = {}


def register(name: str, description: str, parameters: dict):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, parameters, fn)
        return fn
    return deco


def schemas_for(names: list[str]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": REGISTRY[n].name, "description": REGISTRY[n].description, "parameters": REGISTRY[n].parameters}}
        for n in names]


def _coerce(value, spec: dict):
    typ = spec.get("type")
    if typ == "integer":
        return int(float(value))
    if typ == "number":
        return float(value)
    if typ == "string":
        return str(value)
    return value


def validate_args(tool: Tool, args: dict) -> dict:
    """Light JSON-schema check: required keys, known keys, types, enums."""
    props = tool.parameters.get("properties", {})
    clean = {}
    for k, v in args.items():
        if k not in props:
            continue                      # unknown arguments from the model are dropped
        if v is None or v == "":
            continue
        try:
            v = _coerce(v, props[k])
        except (TypeError, ValueError):
            raise ValueError(f"argument '{k}' must be of type {props[k].get('type')}")
        if "enum" in props[k] and v not in props[k]["enum"]:
            raise ValueError(f"argument '{k}' must be one of {props[k]['enum']}")
        clean[k] = v
    missing = [r for r in tool.parameters.get("required", []) if r not in clean]
    if missing:
        raise ValueError(f"missing required argument(s): {', '.join(missing)}")
    return clean


def execute_tool(name: str, raw_args: dict, ctx: ToolContext, allowed: list[str]) -> dict:
    """Run one tool call and always return a JSON-serialisable dict (never raises)."""
    started = time.perf_counter()
    result: dict
    try:
        if name not in allowed or name not in REGISTRY:
            ctx.tracer.event("guardrail", "tool_not_allowed", ctx.agent, {"tool": name})
            return {"error": f"Tool '{name}' is not available to this agent."}
        tool = REGISTRY[name]
        args = validate_args(tool, raw_args)
        result = tool.handler(ctx, **args)
    except ValueError as e:
        result = {"error": str(e)}
    except ActionError as e:
        result = {"error": e.message, "code": e.code}
    except GuardrailViolation as e:
        ctx.tracer.event("guardrail", e.code, ctx.agent, {"message": e.message})
        result = {"error": e.message, "code": e.code}
    except Exception:
        log.exception("tool crashed: %s", name)
        ctx.tracer.event("error", f"tool_crash:{name}", ctx.agent)
        result = {"error": "Internal error while running this tool."}
    ms = (time.perf_counter() - started) * 1000
    ctx.tracer.event("tool_call", name, ctx.agent, {"args": raw_args, "result": result}, latency_ms=ms)
    return result


def result_to_message(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)
