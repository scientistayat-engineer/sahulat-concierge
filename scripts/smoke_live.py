"""Live smoke test against the real LLM (needs GROQ_API_KEY in .env).

Run:  python -m scripts.smoke_live
Walks one full conversation and prints the agent, tools used, latency and cost of each turn.
"""
from backend.app.services import memory
from backend.app.agents.orchestrator import Concierge
from backend.app.core.db import init_db
from backend.app.core.logging_setup import setup_logging
from backend.app.services.seed import seed_if_empty

def main() -> None:
    setup_logging()
    init_db()
    seed_if_empty()
    bot = Concierge()
    sess = memory.create_session("C00002")

    for line in ["I need a plumber in Gulshan tomorrow", "the first one looks good, show me tomorrow slots",
                 "book the first slot", "haan", "if I cancel it later, will I get a refund?"]:
        out = bot.handle_message(sess["id"], line)
        tools = [e["name"] for e in out["trace"] if e["kind"] == "tool_call"]
        m = out["metrics"]
        print(f"\nYOU  : {line}\nBOT  : {out['reply']}\n[{out['agent']}] tools={tools} "
              f"llm_calls={m['llm_calls']} {m['total_latency_ms']}ms ${m['cost_usd']}")


if __name__ == "__main__":
    main()
