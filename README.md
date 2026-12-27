# Delivery NDR Agent

An AI agent that reaches customers after a failed cash-on-delivery attempt, agrees the next step in their
language over a WhatsApp-style chat, and writes the result back to the transport management system (TMS).

**Live demo:** https://delivery-ndr-agent.onrender.com/demo (free hosting: the first load can take about a minute)

## Problem
About 18% of cash-on-delivery orders fail on the first attempt (an NDR, non-delivery report). Each one that
returns to origin (RTO) costs the brand Rs 150-200. The operations desk calls customers by hand and reaches
about a third of them. See [docs/discovery.md](docs/discovery.md).

## Features
- Reads NDRs from the TMS by polling, with an optional webhook.
- Opening message matched to the failure reason; English, Hinglish, Hindi and Tamil.
- Outcomes: re-attempt slot, corrected address with pincode check, switch to prepaid, RTO, opt-out.
- Confirms before writing; idempotent write-backs with retries and a 30 requests/minute limiter.
- One reminder, then hand-off to the team.
- Ops console: filters, chat view, timeline, takeover, metrics. Public demo page.
- Safety: PII masking, no refund or discount promises, STOP opt-out.

## Technology
Python (3.12 in Docker), FastAPI, Uvicorn, httpx, SQLite, plain HTML/JavaScript, pytest, Docker, Render.
Language understanding is rule based, with an optional LLM fallback.

## Workflow
NDR from TMS -> conversation created -> customer replies in chat -> agent proposes a next step -> customer
confirms -> TMS write -> timeline and console updated. Details and diagrams: [ARCHITECTURE.md](ARCHITECTURE.md).

## Setup and local run
Needs Python 3.11 or newer.
```
git clone https://github.com/sireesha-m-5/delivery-ndr-agent.git
cd delivery-ndr-agent
pip install -r requirements.txt
python -m scripts.run_local
```
This creates a sandbox key and starts the app. Demo: http://localhost:8000/demo. Console:
http://localhost:8000/console (local token: `local`).

To run with your own settings, set the variables below and use
`uvicorn app.main:app --port 8000 --no-access-log`.
Without network access: `python -m scripts.demo path/to/ndr_events.jsonl` (in-memory mock TMS).

## Environment variables
`.env.example` lists every variable with a safe placeholder. The app does **not** load `.env` by itself: set
variables in your shell or host. Never commit real values.

| Variable | Purpose | Default |
|---|---|---|
| `TMS_BASE_URL` | TMS address | the sandbox |
| `TMS_API_KEY` | TMS key used for polling and the console | empty |
| `CONSOLE_TOKEN` | Console password; if unset, a random one is printed at start | random |
| `ENABLE_EVAL_HOOKS` | Turns on the automated-test endpoints | `0` |
| `PUBLIC_DEMO` | Turns on `/demo` (sandbox data only) | `0` |
| `WEBHOOK_SECRET` | Secret part of the webhook path | empty (off) |
| `POLL_SECONDS` / `START_BATCH` | Poll interval / new chats per poll | `300` / `50` |
| `REMINDER_MINUTES` | Silence before the reminder | `45` |
| `DB_PATH` | SQLite file | `data/agent.db` |
| `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL` | Optional fallback: `anthropic` or `openai`-compatible | off |

## Instructions for evaluators
**Public demo, no login.** Open `/demo`, pick a delivery, choose **Chat as customer**. Use a new delivery for
each example. Deliveries are booked for today to 3 days ahead, never Sunday.

| Delivery marked | Type | Result |
|---|---|---|
| Customer not reachable | `tomorrow evening` (or a weekday name), then `yes` | re-attempt booked |
| Cash not ready | `can I pay online`, then `yes` | switched to prepaid |
| Refused at door | `cancel it`, then `yes` | marked for return |
| Address problem | `Flat 302, Shanti Apartments, Sector 21, near SBI ATM, 560038`, then `yes` | address updated |
| Any | `STOP` | opted out |

**Team console, private.** `/console` needs the `CONSOLE_TOKEN` set on the server. It is not published here;
the project owner shares it privately on request. It shows chats, timelines and metrics, and allows takeover.

**Automated test hooks** (when `ENABLE_EVAL_HOOKS=1`):
```
POST /api/eval/conversations                  {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
POST /api/eval/conversations/{id}/messages    {"text"}               -> {"messages": [{"text"}]}
```

## Tests
```
pytest -q
```
Result on 27 Dec 2026: **114 passed, 0 failed** (mock TMS; no network needed).

| Extra evaluation (rules only, mock TMS) | Result |
|---|---|
| 300 pilot samples, before the rules were written against them | 195/300 (65%) |
| 300 pilot samples, after tuning on them | 300/300 |
| 22 new paraphrases, first try | 7/22 (32%) |

The 300/300 is not an estimate of accuracy on new conversations. The 22-phrase result is closer; those phrases
were added afterwards. The LLM fallback is tested only against a stub.

`python -m scripts.eval_conversations sample_conversations.jsonl --message-inr 0.136` reproduces the sample run
(the pilot pack is not in this repository). It gives about Rs 0.66 in messaging per rescued shipment, assuming
Rs 0.115 per message plus 18% GST, excluding provider and LLM fees.

Against live services: `python -m scripts.live_smoke` (sandbox) and
`python -m scripts.verify_deploy <app-url>` (deployment).

## Deployment
`render.yaml` and `Dockerfile` are included. Set secrets in the host's environment settings. Run one instance.

## Feature status
| Feature (brief) | Status | Note |
|---|---|---|
| M1 Discovery note | Completed | |
| M2 TMS integration | Completed | retries, limiter, pagination, idempotency keys |
| M3 Conversation agent | Partially | all flows built; unusual phrasing is often missed without an LLM |
| M4 Write-back and timeline | Completed | |
| M5 Ops console | Completed | time to resolve is an average |
| M6 Safety | Partially | masking is pattern based; see limits |
| G1 Eval harness and cost | Completed | |
| G2 Per-brand config | Completed | `config/brands.json`; tone changes the greeting only |
| Bonus: pincode check | Completed | |
| Bonus: Hindi and Tamil script | Completed | |
| Bonus: voice call | Not implemented | |

## Known limitations
- On Render's free plan the service sleeps when idle, so reminders and polling stop. The database is lost on
  restart, **including the local opt-out list**, so an opted-out customer could be messaged again. Real use
  needs an always-on instance with a persistent disk.
- PII masking covers phones, emails, long numbers and the customer's name. Address detection is a heuristic;
  an unusual location phrase could still reach the LLM if one is configured.
- `/demo` lets anyone read and act in sandbox chats. Never enable it with real data.
- TMS keys are stored unencrypted in SQLite.
- The 30 requests/minute limit makes replies wait under heavy load.
- One process only: the rate limiter and locks are in memory.
- The sandbox gives no city for a pincode; it is derived for ten city prefixes, otherwise flagged.

## AI usage log
This project was built with heavy AI assistance. It was not developed independently.

| Tool | Used for |
|---|---|
| Claude (Anthropic) | Wrote the application code, tests, UI and documents; diagnosed and fixed reported bugs; explained deployment |
| ChatGPT | Submission planning and drafting requests |
| Optional runtime LLM | Classifies messages the rules miss (only if configured) |

**Developer's part:** supplied the brief and pilot pack, ran the live sandbox smoke test, created the
repository, deployed on Render, tried the console and reported problems, and decided the access design (public
demo, private console). Unit tests and browser checks were run by Claude in its own workspace.
