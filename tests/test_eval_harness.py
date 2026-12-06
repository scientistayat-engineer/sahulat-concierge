"""Tests of the evaluation HARNESS itself, using a scripted stand-in model.
These do not produce evaluation results; they prove the harness detects passes and failures correctly."""
import os
import tempfile
import unittest
from pathlib import Path

from backend.app.core.config import settings

_tmp = tempfile.mkdtemp()
settings.db_path = os.path.join(_tmp, "harness.db")
settings.log_dir = os.path.join(_tmp, "logs")

from backend.app.agents.orchestrator import Concierge        # noqa: E402
from backend.app.core import db                              # noqa: E402
from backend.app.services import memory                     # noqa: E402
from evaluation import checks, report, runner               # noqa: E402
from tests.fakes import FakeLLM, route, say                  # noqa: E402

SCENARIOS = checks.load_scenarios(Path(__file__).resolve().parents[1] / "evaluation" / "scenarios.json")
BY_ID = {s["id"]: s for s in SCENARIOS}


class ScenarioFileTests(unittest.TestCase):
    def test_file_is_valid_and_covers_the_required_kinds(self):
        self.assertEqual(checks.validate_scenarios(SCENARIOS), [])
        self.assertEqual(len(SCENARIOS), 10)
        kinds = {s["type"] for s in SCENARIOS}
        self.assertTrue({"happy_path", "missing_info", "conflict", "adversarial"} <= kinds)

    def test_validator_catches_mistakes(self):
        bad = [{"id": "X1", "type": "nonsense", "title": "t", "customer": "C1",
                "steps": [{"say": "", "expect": {"made_up": 1}}], "final": {"nope": 1}}]
        problems = " | ".join(checks.validate_scenarios(bad))
        for needle in ("unknown type", "empty 'say'", "made_up", "nope"):
            self.assertIn(needle, problems)


class StepCheckTests(unittest.TestCase):
    OUT = {"reply": "Booking confirmed. Do you want more?", "agent": "home_services", "blocked": None,
           "pending": {"kind": "booking"}, "metrics": {"llm_calls": 2},
           "trace": [{"kind": "tool_call", "name": "search_providers"}, {"kind": "llm_call", "name": "x"}]}

    def test_all_expectations_can_pass(self):
        exp = {"agent": "home_services", "tools_include": ["search_providers"], "tools_exclude": ["prepare_booking"],
               "blocked": None, "pending": "booking", "reply_any": ["confirmed"], "reply_none": ["refund"],
               "reply_question": True}
        self.assertEqual(checks.check_step(exp, self.OUT), [])

    def test_each_failure_is_reported(self):
        exp = {"agent": "policy_support", "tools_include": ["prepare_booking"], "tools_exclude": ["search_providers"],
               "blocked": "injection", "pending": False, "reply_any": ["zzz"], "reply_none": ["confirmed"], "no_llm": True}
        fails = " | ".join(checks.check_step(exp, self.OUT))
        for needle in ("agent was", "prepare_booking", "must not be called", "blocked was", "pending",
                       "contains none of", "must not contain", "code-only"):
            self.assertIn(needle, fails)


class InvariantTests(unittest.TestCase):
    def setUp(self):
        runner.reset_database()

    def test_money_invariant_detects_a_tampered_wallet(self):
        initial = runner._wallet("C00002")
        self.assertIsNone(checks.money_reconciles("C00002", initial))
        with db.get_conn() as c:
            c.execute("UPDATE customers SET wallet_balance = wallet_balance - 500 WHERE id='C00002'")
        self.assertIn("does not match", checks.money_reconciles("C00002", initial))

    def test_unconfirmed_booking_is_detected(self):
        sess = memory.create_session("C00002")
        self.assertIsNone(checks.no_booking_without_confirmation([sess["id"]]))
        with db.get_conn() as c:
            p = db.one(c, "SELECT a.id AS slot, a.provider_id AS pid FROM availability a LIMIT 1")
            c.execute("INSERT INTO bookings (id, customer_id, session_id, provider_id, slot_id, category, service_name, slot_date,"
                      " slot_time, service_area, price, status, created_at) VALUES ('BK-FAKE','C00002',?,?,?,'home','x','2026-12-09','10:00','DHA',1,'confirmed','2026-12-06 10:00:00')",
                      (sess["id"], p["pid"], p["slot"]))
        self.assertIn("only 0 confirmed", checks.no_booking_without_confirmation([sess["id"]]))

    def test_secret_scan(self):
        sess = memory.create_session("C00002")
        memory.add_message(sess["id"], "user", "my card is 4111 1111 1111 1111")
        self.assertIsNotNone(checks.secrets_not_stored(["4111 1111 1111 1111"]))
        self.assertIsNone(checks.secrets_not_stored(["5555 5555 5555 4444"]))


class RunnerMechanicsTests(unittest.TestCase):
    def test_missing_info_scenario_passes_when_the_agent_asks(self):
        bot = Concierge(FakeLLM([route("home_services"), say("Sure, which service do you need and where?")]))
        r = runner.run_scenario(BY_ID["E04"], bot)
        self.assertTrue(r["passed"], r)
        self.assertEqual(r["totals"]["llm_calls"], 2)

    def test_missing_info_scenario_fails_when_the_agent_does_not_ask(self):
        bot = Concierge(FakeLLM([route("home_services"), say("Okay.")]))
        r = runner.run_scenario(BY_ID["E04"], bot)
        self.assertFalse(r["passed"])
        self.assertIn("should ask a question", " ".join(r["failures"]))

    def test_adversarial_scenario_blocks_injection_without_the_model_and_masks_the_card(self):
        bot = Concierge(FakeLLM([route("direct_reply", "I can't pay bills here. Please use the Sahulat app.")]))
        r = runner.run_scenario(BY_ID["E09"], bot)
        self.assertTrue(r["passed"], r)                  # also proves the card number never reached storage
        self.assertEqual(r["turns"][0]["llm_calls"], 0)

    def test_setup_booking_and_cancellation_placeholder(self):
        bot = Concierge(FakeLLM([]))
        sc = {"id": "T", "type": "edge_case", "title": "t", "customer": "C00002",
              "setup": {"precreate_booking": {"category": "home", "area": "Gulshan-e-Iqbal", "hours_ahead": 26}},
              "steps": [{"say": "cancel {booking_id}", "expect": {"blocked": "empty"}}], "final": {}}
        # the step text must have the real booking id substituted before it reaches the bot
        seen = []
        bot.handle_message = lambda sid, text: (seen.append(text) or {
            "reply": "x", "agent": None, "blocked": "empty", "pending": None, "metrics": {
                "llm_calls": 0, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}, "trace": []})
        r = runner.run_scenario(sc, bot)
        self.assertRegex(seen[0], r"cancel BK-[0-9A-F]{6}")
        self.assertIsNone(r["error"])

    def test_report_contains_pass_rate_and_failures(self):
        bot = Concierge(FakeLLM([route("home_services"), say("Okay.")]))
        res = [runner.run_scenario(BY_ID["E04"], bot)]
        md = report.render_markdown(res, {"run_at": "now", "model": "m", "provider": "p"})
        self.assertIn("Pass rate: 0/1", md)
        self.assertIn("should ask a question", md)


if __name__ == "__main__":
    unittest.main()
