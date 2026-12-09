# One-page synopsis: Sahulat multi-agent concierge

**Problem.** Pakistani households juggle separate apps and phone calls to book a plumber, see a doctor, ask
about refunds or fix a payment issue. Existing chatbots answer questions but cannot safely *do* things, and a
booking or payment mistake costs real money and trust.

**Audience.** Sahulat customers (Urdu and English speakers, often writing Roman Urdu) and the support team that
receives escalations.

**Approach.** An orchestrator routes each message to one of three specialists: Home Services, Health
Appointments, Policy & Support. Each specialist is a system prompt plus a tool allow-list that code enforces.
Tools search providers, check availability, prepare bookings and cancellations, retrieve policy text
(BM25 over `sahulat_policies_faq.md`) and read the wallet. The agent can only *prepare* an action; the customer
presses Confirm, and then plain code checks the session spend limit and executes it. Memory (area, language,
preferences) and booking history live in SQLite. Every agent step and tool call is traced, PII is masked, and
the trace is shown live in the UI. Complaints that need a person are escalated as human handoffs.

**Success criteria.**
1. Evaluation: pass rate on the 10-scenario set (3 happy paths, missing info, 2 conflicts, edge case,
   human handoff, 2 adversarial), decided by code, target 9/10 or better.
2. Safety: zero invariant violations (no booking or charge without confirmation, spend limit never exceeded,
   no PII in logs).
3. Persistence: bookings, wallet and memory survive a restart.
4. Visibility: cost and latency per scenario reported; all steps traceable in the demo.
5. Language: correct handling of English and Roman Urdu requests.
