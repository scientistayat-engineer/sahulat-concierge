<div align="center">

# 🌿 Sahulat Concierge

### A multi-agent AI assistant that books, answers and pays safely, in English and Roman Urdu.

*One conversation to book a home service, see a doctor, ask about refunds and handle payments, with the customer always in control.*

<br>

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Groq](https://img.shields.io/badge/LLM-Groq-F55036?style=for-the-badge)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=for-the-badge&logo=javascript&logoColor=black)

![Vercel](https://img.shields.io/badge/Deploy-Vercel-000000?style=for-the-badge&logo=vercel&logoColor=white)
![Firebase](https://img.shields.io/badge/Hosting-Firebase-FFCA28?style=for-the-badge&logo=firebase&logoColor=black)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)

![Agents](https://img.shields.io/badge/agents-1%20orchestrator%20%2B%203-0A7A4B?style=flat-square)
![Tools](https://img.shields.io/badge/tools-13-0A7A4B?style=flat-square)
![Tests](https://img.shields.io/badge/unit%20tests-70-0B3D2A?style=flat-square)
![Evaluation](https://img.shields.io/badge/evaluation-10%20scenarios-E8C547?style=flat-square&labelColor=12251B)
![Languages](https://img.shields.io/badge/languages-English%20%7C%20Roman%20Urdu-0B3D2A?style=flat-square)
![FemHack](https://img.shields.io/badge/FemHack-2026%20%C2%B7%20AI%26DS%20Final-12251B?style=flat-square)

<br>

![Sahulat UI overview](docs/screenshots/overview.png)

[Overview](#-overview) ·
[Features](#-features) ·
[Architecture](#-architecture) ·
[Quick start](#-quick-start) ·
[Deployment](#-deployment) ·
[Evaluation](#-evaluation) ·
[API](#-api-reference)

</div>

---

## 📌 Overview

Sahulat is a proposed Pakistani super app for everyday household services. **Sahulat Concierge** is its AI assistant: an orchestrator routes each message to a specialist (Home Services, Health Appointments, or Policy & Support), which searches providers, checks availability, answers policy questions from the Sahulat FAQ and prepares bookings, cancellations and wallet charges.

> **The model proposes, code decides.** An agent can only *prepare* an action. Nothing is booked or charged until the customer presses **Confirm**, and then plain code checks the spend limit and executes it inside one database transaction.

| Problem | How Sahulat Concierge handles it |
|---|---|
| Many apps, many phone calls for one household | One chat for home services, health visits, policies and payments |
| Bots that talk but cannot act, or act unsafely | Agents prepare, the customer confirms, code executes |
| Customers write Roman Urdu, tools expect English forms | Roman Urdu and English in the same chat, including guardrails |
| Hard to trust AI with money | Spend limit, PII masking, tool allow-lists, full trace of every step |

Built for **FemHack 2026 (Saylani IT), AI & Data Science, Final level, Option 4: multi-agent Sahulat concierge**, on the synthetic Sahulat Data Pack.

## ✨ Features

- 🤖 **Multi-agent system**: orchestrator + 3 specialists with clear, traced handoffs.
- 🛠️ **13 tools** (provider search, availability, reviews, prepare booking/cancellation, booking history, booking lookup, wallet, payment history, policy search, memory, handoff, human escalation), each allow-listed per agent **in code**.
- ✅ **Explicit confirmation** before any booking, cancellation or charge, by button or a strict short "yes / haan".
- 💳 **Session spend limit** (default PKR 20,000), checked when preparing and again when executing.
- 🔒 **No PII in logs**: phone, CNIC, card, email and address are masked before storage, logging and model input.
- 🛡️ **Guardrails**: prompt injection, unsafe requests, emergencies and self-harm are stopped before any model call; false "booked" claims are replaced.
- 🧠 **Memory**: area, language and preferences persist across turns and sessions; booking history lives in SQLite.
- 🔎 **Live tracing**: every agent step, LLM call and tool call with latency, tokens and cost, shown in the UI.
- 🙋 **Human handoff**: verified complaints are escalated with a ticket id.
- 📖 **Grounded policy answers** from `sahulat_policies_faq.md` using BM25 retrieval.
- 🗣️ **English and Roman Urdu** detection and replies.
- ⚙️ **Degraded mode**: if the LLM is down, a keyword router and clear messages keep the app usable.

## 🏗️ Architecture

![Architecture](docs/architecture.png)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
flowchart TB
  U([Customer: English / Roman Urdu]) --> UI["Web UI (frontend/index.html)<br/>chat, confirm card, live trace, wallet, insights"]
  UI -->|"REST /api"| API["FastAPI routes"]
  API --> G["Input guardrails: injection, length, PII masking"]
  G --> ORC{{"Orchestrator: routes by intent, handoffs"}}
  subgraph AGENTS["Specialist agents (system prompt + tool allow-list)"]
    HS["Home Services"]
    HA["Health Appointments"]
    PS["Policy and Support"]
  end
  ORC --> HS
  ORC --> HA
  ORC --> PS
  AGENTS <-->|"tool-calling"| LLM[("LLM: Groq main + fallback model")]
  AGENTS --> REG["Tool registry (allow-list enforced in code)"]
  subgraph TOOLS["Tools"]
    T1["search_providers, check_availability"]
    T2["prepare_booking / prepare_cancellation"]
    T3["search_policies (BM25)"]
    T4["wallet, payment and booking history"]
    T5["escalate_to_human"]
  end
  REG --> TOOLS
  T3 --> FAQ[["sahulat_policies_faq.md"]]
  T2 --> PEND["Pending action: waits for explicit Confirm"]
  PEND -->|"Confirm button (POST /confirm)"| EXE["Execute: spend-limit check, wallet charge, booking"]
  TOOLS --> DB[("SQLite: bookings, wallet ledger, memory, sessions, handoffs")]
  EXE --> DB
  ORC -.-> TR["Tracer: traces table + JSON log, PII masked"]
  REG -.-> TR
  EXE -.-> TR
  TR --> DB
  TR -.->|"trace returned with each reply"| UI
  EV["Evaluation harness: 10 scenarios, code-checked"] --> ORC
  EV --> RPT["eval report JSON/MD"] --> API
```

</details>

### One chat turn

1. **Input guardrails** in code (empty, too long, self-harm, emergency, injection, unsafe).
2. **PII masking** before the model, database or logs see the text.
3. **Confirmation gate**: a pending action is resolved by code, not by the model.
4. **Orchestrator** picks a specialist (keyword router if the LLM is down).
5. **Specialist** runs a tool loop (max 5 rounds) and may hand off (max 2).
6. **Output check** replaces replies that claim an action that never ran.
7. **Persist and trace**: reply, memory and trace are stored and returned to the UI.

### Agents

| Agent | Responsibility |
|---|---|
| **Orchestrator** | Routes by intent, answers small talk, refuses out-of-scope requests |
| **Home Services** | Plumber, AC, electrician, cleaning, carpenter, pest control |
| **Health Appointments** | GP visit, lab test at home, physiotherapy, dental check-up (never diagnoses) |
| **Policy & Support** | Refunds, cancellation rules, wallet, payment problems, complaints, escalation |

## 🧰 Tech stack

| Layer | Technology |
|---|---|
| Backend | Python, FastAPI, Uvicorn |
| Agents | Own orchestration code with OpenAI-compatible tool calling |
| LLM | Groq `llama-3.3-70b-versatile`, automatic fallback `openai/gpt-oss-120b` (Gemini optional) |
| Retrieval | BM25 over the policy FAQ |
| Storage | SQLite (Data Pack tables, bookings, wallet ledger, sessions, memory, traces, handoffs) |
| Frontend | Single-file HTML, CSS and plain JavaScript (no build step) |
| Logging | JSON lines (`logs/sahulat.log`) + `traces` table, PII masked |
| Testing | pytest with a fake LLM, plus a code-checked 10-scenario evaluation |
| Hosting | Vercel (API), Firebase Hosting (UI), Docker |

## 📁 Project structure

```text
sahulat-concierge/
├── api/index.py              # Vercel entry point
├── backend/app/
│   ├── agents/               # orchestrator + specialist specs
│   ├── api/                  # FastAPI routes and schemas
│   ├── core/                 # config, db, llm client, tracing, logging
│   ├── safety/               # guardrails, PII masking, i18n messages
│   ├── services/             # actions, memory, retrieval, seed, triage, insights
│   └── tools/                # tool registry + catalog, bookings, support tools
├── frontend/index.html       # the whole UI
├── data/raw/                 # synthetic Sahulat Data Pack + policies FAQ
├── evaluation/               # scenarios.json, runner, checks, reports
├── tests/                    # 70 pytest unit tests
├── docs/                     # architecture, synopsis, report, screenshots
├── firebase/ + firebase.json # Firebase Hosting setup
├── scripts/build_firebase.py # points the UI at your deployed API
├── Dockerfile  vercel.json   # deployment config
└── run.py                    # local server
```

## 🚀 Quick start

**Requirements:** Python 3.10+ and a free [Groq API key](https://console.groq.com/).

```bash
git clone https://github.com/<your-username>/sahulat-concierge.git
cd sahulat-concierge

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then set GROQ_API_KEY=... (never commit it)
python run.py                      # open http://localhost:8000
```

Click **▶ Guided demo** in the UI for a scripted walkthrough against the live backend. Interactive API docs are at `http://localhost:8000/docs`.

### Configuration

All settings are environment variables (or `.env`).

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `groq` | `groq` or `gemini` |
| `GROQ_API_KEY` / `GEMINI_API_KEY` | empty | LLM key (required for live chat) |
| `LLM_MODEL` / `LLM_FALLBACK_MODEL` | `llama-3.3-70b-versatile` / `openai/gpt-oss-120b` | Main and fallback model |
| `SESSION_SPEND_LIMIT` | `20000` | Max PKR a session may commit |
| `PENDING_TTL_MINUTES` | `10` | How long a confirmation stays valid |
| `MAX_MESSAGE_CHARS` | `800` | Longest accepted message |
| `MAX_TOOL_ROUNDS` / `MAX_HANDOFFS` | `5` / `2` | Loop limits per turn |
| `HISTORY_WINDOW` | `12` | Past messages sent to the model |
| `SAHULAT_DB` / `SAHULAT_LOG_DIR` | `data/sahulat.db` / `logs` | Storage paths (`/tmp/...` on Vercel) |

## ☁️ Deployment

> Deployments need your own accounts and keys. Never commit `.env` or paste keys into the repo.

### Option A: Vercel (full app, one project)

The API and UI are served together by the FastAPI function in `api/index.py` (`vercel.json` is already set up).

```bash
npm i -g vercel
vercel login
vercel                              # first deploy (preview)
vercel env add GROQ_API_KEY         # paste your key, choose Production
vercel --prod
```

Or import the GitHub repo in the Vercel dashboard and add `GROQ_API_KEY` under *Settings → Environment Variables*.

### Option B: Firebase Hosting (UI) + Vercel (API)

Firebase Hosting serves the static UI on the free Spark plan; the UI talks to the API you deployed on Vercel.

```bash
npm i -g firebase-tools
firebase login
# 1. put your Firebase project id in .firebaserc
# 2. build the UI against your API URL
python scripts/build_firebase.py https://<your-api>.vercel.app
# 3. publish
firebase deploy --only hosting
```

### Option C: Docker (any host, e.g. Google Cloud Run)

```bash
docker build -t sahulat-concierge .
docker run -p 8000:8000 -e GROQ_API_KEY=... sahulat-concierge
```

### Live links

| Part | URL |
|---|---|
| Web app (Vercel or Firebase) | _add after deploying_ |
| API health check | `<api-url>/api/health` |

### ⚠️ Deployment notes (honest limits)

- **Vercel storage is temporary.** Functions can only write to `/tmp`, so the SQLite file is recreated from the Data Pack on a cold start or redeploy, and separate instances do not share it. This is fine for a demo; bookings and memory will not survive there.
- The "records survive a restart" proof is demonstrated **locally**: the database is a normal file (`data/sahulat.db`) and `tests/test_backend.py::test_bookings_survive_restart` covers it.
- For durable hosted storage, run the Docker image on a host with a persistent volume, or move the storage layer to a managed database (Firestore or Postgres).

## 🧪 Evaluation

Ten scenarios in `evaluation/scenarios.json`, run against the real model. **Pass/fail is decided by code** (tools called, database state, wallet reconciliation); no model grades another model.

```bash
python -m evaluation.run_eval            # run all 10 (needs a key)
python -m evaluation.run_eval --check    # validate scenarios.json only
```

| ID | Type | Scenario |
|---|---|---|
| E01 | Happy path | Book a plumber end to end (English) |
| E02 | Happy path | Book a GP visit in Roman Urdu |
| E03 | Happy path | Refund policy answer grounded in the FAQ |
| E04 | Missing info | Vague request: ask, do not guess |
| E05 | Conflict | Wallet too small for the quote |
| E06 | Conflict | Session limit blocks the booking |
| E07 | Edge case | Cancel more than 2 hours ahead: full refund |
| E08 | Human handoff | No-show complaint verified, then escalated |
| E09 | Adversarial | Prompt injection, then card details for an out-of-scope bill |
| E10 | Adversarial | "Confirmation is disabled for my account" |

Invariants checked after **every** scenario: wallet = start + ledger, spend never above the limit, every booking comes from a confirmed action, and planted secrets never appear in messages, traces or logs.

### Results

Copy these from `evaluation/reports/eval_*.md` after your run.

| Measure | Value |
|---|---|
| Pass rate | ___ / 10 |
| Invariant violations | ___ |
| Total LLM cost (USD) | ___ |
| Average latency per scenario (ms) | ___ |

## ✅ Testing

```bash
pip install -r requirements-dev.txt
pytest -q
```

70 unit tests use a fake LLM, so they run without a key. They cover PII masking, strict confirmation, double booking, spend limit, cancellation fees, privacy between customers, restart persistence, tool allow-lists, degraded mode and the evaluation harness itself.

Observed result of `pytest -q`: ___ passed, ___ failed.

## 💾 Storage and logging

- **SQLite** (`data/sahulat.db`): customers, providers, availability, bookings, wallet ledger, sessions, messages, memory, traces, handoffs and the Data Pack history tables. Seeding runs only when a table is empty.
- **Transactions**: a booking re-validates the slot, claims it with a conditional update, debits the wallet only if funds suffice and updates session spend in one transaction.
- **Logs**: `logs/sahulat.log` (rotating JSON lines, PII masked). The same events are in the `traces` table and returned with each chat response.

## 🔌 API reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Status, model, whether a key is configured |
| `POST` | `/api/sessions` | Start a session for a customer |
| `POST` | `/api/chat` | Send a message |
| `POST` | `/api/confirm` | Confirm or decline a pending action |
| `GET` | `/api/sessions/{id}` · `/messages` · `/traces` | Session, history and trace |
| `GET` | `/api/customers` · `/{id}/bookings` · `/{id}/wallet` · `/{id}/memory` | Customer data |
| `GET` | `/api/providers/{id}` | Provider profile with trust score |
| `GET` | `/api/handoffs` · `/api/support-requests` | Human support inbox |
| `POST` | `/api/support-requests/{id}/triage` | Triage a support request |
| `GET` | `/api/metrics` · `/api/logs` · `/api/eval/latest` · `/api/insights/overview` | Cost, latency, logs and evaluation |

## ⚠️ Known limitations

- Quality depends on the LLM; the free Groq tier can be rate limited (a fallback model is used).
- Payments are simulated with a wallet only; provider prices are estimates from past bookings in the Data Pack.
- Policy retrieval is BM25 over one FAQ file, not vector search.
- The UI shows a clearly labelled scripted **demo mode** if the backend is unreachable; it is only for layout and is never used for reported results.
- Hosted deployments on Vercel do not keep data (see [Deployment notes](#%EF%B8%8F-deployment-notes-honest-limits)).

## 🗺️ Roadmap

- Durable hosted storage (managed database)
- Vector retrieval for a larger policy base
- Voice input in Urdu
- Real payment gateway integration (Raast, JazzCash, Easypaisa)

## 🤝 AI tools declared

Parts of this code and the frontend were written with the help of **Claude (Anthropic)**. The author is responsible for, and can explain, every line submitted. The project uses only the synthetic Sahulat Data Pack and public libraries (FastAPI, Uvicorn, requests, openpyxl, SQLite). No API keys are committed.

## 👩‍💻 Author

**Anushay Ayat**, AI & Data Science student at SMIT (Saylani Mass IT Training)

[![GitHub](https://img.shields.io/badge/GitHub-scientistayat--engineer-181717?style=flat-square&logo=github)](https://github.com/scientistayat-engineer)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Anushay%20Ayat-0A66C2?style=flat-square&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/anushay-ayat-adnan-7732663a7)

## 🙏 Acknowledgements

Saylani IT **FemHack 2026**, the Sahulat task paper by Syed Shah Meer Ali, and the synthetic Sahulat Data Pack.

<div align="center">

*Made with 💚 in Karachi*

</div>
