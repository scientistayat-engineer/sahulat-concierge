"""Run the 10-scenario evaluation against the real LLM.

    python -m evaluation.run_eval                 # all scenarios
    python -m evaluation.run_eval --only E01,E05  # a few
    python -m evaluation.run_eval --check         # validate scenarios.json only (no key needed)

Needs GROQ_API_KEY (or GEMINI_API_KEY) in .env. It uses its own throw-away database,
never the app's data/sahulat.db.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

from backend.app.core.config import ROOT, settings

EVAL_DIR = Path(__file__).resolve().parent
RUNTIME = EVAL_DIR / ".runtime"
settings.db_path = str(RUNTIME / "eval.db")          # isolate before anything touches the database
settings.log_dir = str(RUNTIME / "logs")

from backend.app.agents.orchestrator import Concierge          # noqa: E402
from backend.app.core.logging_setup import setup_logging       # noqa: E402
from evaluation import checks, report, runner                  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma separated scenario ids, e.g. E01,E05")
    ap.add_argument("--check", action="store_true", help="only validate scenarios.json")
    args = ap.parse_args()

    scenarios = checks.load_scenarios(EVAL_DIR / "scenarios.json")
    problems = checks.validate_scenarios(scenarios)
    if problems:
        print("scenarios.json has problems:\n  " + "\n  ".join(problems))
        return 2
    if args.check:
        print(f"scenarios.json is valid: {len(scenarios)} scenarios")
        return 0
    if not settings.llm_api_key:
        print("No LLM key found. Put GROQ_API_KEY in .env (see .env.example). The evaluation only counts real model runs.")
        return 2

    RUNTIME.mkdir(parents=True, exist_ok=True)
    setup_logging()
    only = set(args.only.split(",")) if args.only else None
    results = runner.run_all(scenarios, Concierge(), only)
    meta = {"run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "model": settings.llm_model,
            "provider": settings.llm_provider, "scenario_file_version": 1}
    jpath, mpath = report.write_reports(results, meta, EVAL_DIR / "reports")
    s = report.summarise(results)
    print(f"\nPass rate: {s['passed']}/{s['scenarios']} ({s['pass_rate_pct']}%)  cost ${s['total_cost_usd']}")
    print(f"Report: {mpath.relative_to(ROOT)}")
    return 0 if s["passed"] == s["scenarios"] else 1


if __name__ == "__main__":
    sys.exit(main())
