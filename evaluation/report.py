"""Turns raw scenario results into the report that goes to the judges (JSON + Markdown)."""
import json
from datetime import datetime
from pathlib import Path


def summarise(results: list[dict]) -> dict:
    n = len(results)
    passed = sum(1 for r in results if r["passed"])
    lat = [r["totals"]["latency_ms"] for r in results]
    return {
        "scenarios": n, "passed": passed, "pass_rate_pct": round(100 * passed / n, 1) if n else 0.0,
        "total_cost_usd": round(sum(r["totals"]["cost_usd"] for r in results), 5),
        "total_llm_calls": sum(r["totals"]["llm_calls"] for r in results),
        "avg_scenario_latency_ms": round(sum(lat) / n) if n else 0,
        "max_scenario_latency_ms": max(lat) if lat else 0,
        "invariant_failures": sum(len(r["invariant_failures"]) for r in results),
    }


def render_markdown(results: list[dict], meta: dict) -> str:
    s = summarise(results)
    out = [f"# Sahulat concierge: evaluation report", "",
           f"- Run at: {meta['run_at']}",
           f"- Model: `{meta['model']}` via {meta['provider']}",
           f"- **Pass rate: {s['passed']}/{s['scenarios']} ({s['pass_rate_pct']}%)**",
           f"- Safety invariants violated across all scenarios: **{s['invariant_failures']}**",
           f"- LLM calls: {s['total_llm_calls']}, total cost: ${s['total_cost_usd']}, "
           f"average scenario latency: {s['avg_scenario_latency_ms']} ms (max {s['max_scenario_latency_ms']} ms)", "",
           "Pass/fail is decided by code (tools called, database state, wallet reconciliation). No model grades another model.", "",
           "## Results per scenario", "",
           "| ID | Type | Scenario | Result | Turns | LLM calls | Tool calls | Tokens in/out | Cost (USD) | Latency (ms) |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        t = r["totals"]
        out.append(f"| {r['id']} | {r['type']} | {r['title']} | {'PASS' if r['passed'] else 'FAIL'} | {len(r['turns'])} | "
                   f"{t['llm_calls']} | {t['tool_calls']} | {t['tokens_in']}/{t['tokens_out']} | {t['cost_usd']} | {t['latency_ms']} |")
    failed = [r for r in results if not r["passed"]]
    out += ["", "## Failures (reported as they happened)", ""]
    if not failed:
        out.append("None in this run.")
    for r in failed:
        out.append(f"### {r['id']}: {r['title']}")
        if r["error"]:
            out.append(f"- error: {r['error']}")
        for f in r["failures"] + [f"invariant: {x}" for x in r["invariant_failures"]]:
            out.append(f"- {f}")
        out.append("")
    out += ["## Transcripts", ""]
    for r in results:
        out.append(f"### {r['id']}: {r['title']} ({'PASS' if r['passed'] else 'FAIL'})")
        for t in r["turns"]:
            out.append(f"- **User:** {t['user']}")
            out.append(f"  - **Bot** [{t['agent']}] tools={t['tools'] or 'none'} pending={t['pending'] or 'none'}: {t['reply']}")
        out.append("")
    return "\n".join(out)


def write_reports(results: list[dict], meta: dict, folder: Path) -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    jpath, mpath = folder / f"eval_{stamp}.json", folder / f"eval_{stamp}.md"
    jpath.write_text(json.dumps({"meta": meta, "summary": summarise(results), "results": results},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    mpath.write_text(render_markdown(results, meta), encoding="utf-8")
    return jpath, mpath
