# Delivery NDR Agent

An AI-powered agent that helps recover failed cash-on-delivery (COD) deliveries by contacting customers through a WhatsApp-style chat, understanding their responses in their preferred language, and updating the Transport Management System (TMS).

**Live Demo:** https://delivery-ndr-agent.onrender.com/demo

*Note: The free hosting service may take around a minute to start after being idle.*

## Problem Statement

Approximately 18% of COD orders fail on the first delivery attempt. Each return-to-origin (RTO) shipment costs a brand approximately ₹150–₹200.

Operations teams often rely on manual customer calls to resolve delivery failures, which is time-consuming and difficult to scale.

This project automates customer communication and helps resolve failed deliveries before they become RTOs.

For more details, see [Discovery Notes](docs/discovery.md).

## Key Features

- Retrieves NDR events from the TMS through polling, with optional webhook support.
- Understands customer messages in English, Hinglish, Hindi and Tamil.
- Identifies delivery issues and suggests appropriate resolutions.
- Supports delivery re-attempt scheduling, address correction, prepaid conversion, RTO and opt-out.
- Confirms customer decisions before performing TMS updates.
- Implements idempotent write-backs, retries and rate limiting.
- Sends one reminder before handing unresolved conversations to the operations team.
- Provides an operations console with filters, conversation history, timelines, takeover and metrics.
- Includes a public demo for evaluation.
- Implements PII masking and STOP-based opt-out handling.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, FastAPI |
| Server | Uvicorn |
| HTTP Client | httpx |
| Database | SQLite |
| Frontend | HTML, CSS, JavaScript |
| Language Understanding | Rule-based NLU with optional LLM fallback |
| Testing | pytest |
| Deployment | Docker, Render |

## System Workflow

1. The application retrieves failed delivery events from the TMS.
2. A conversation is created based on the delivery failure reason.
3. The customer receives an appropriate opening message.
4. The agent understands the customer's response and proposes a resolution.
5. The customer confirms the proposed action.
6. The application updates the TMS and records the outcome.
7. The operations console displays the conversation and its timeline.

See [Architecture Documentation](ARCHITECTURE.md) for implementation details.

## Setup and Local Execution

**Requirements:** Python 3.11 or newer.

Clone the repository:

```bash
git clone https://github.com/sireesha-m-5/delivery-ndr-agent.git
cd delivery-ndr-agent
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the application:

```bash
python -m scripts.run_local
```

The application starts on:

- Demo: http://localhost:8000/demo
- Operations Console: http://localhost:8000/console

The local console token is `local`.

For offline testing with mock TMS data:

```bash
python -m scripts.demo path/to/ndr_events.jsonl
```

## Environment Configuration

The `.env.example` file contains the available configuration variables.

The application does not automatically load `.env`. Configure environment variables in your shell or deployment platform.

| Variable | Purpose | Default |
|---|---|---|
| `TMS_BASE_URL` | TMS API address | Sandbox URL |
| `TMS_API_KEY` | TMS authentication key | Empty |
| `CONSOLE_TOKEN` | Operations console authentication | Random |
| `ENABLE_EVAL_HOOKS` | Enables evaluation endpoints | `0` |
| `PUBLIC_DEMO` | Enables public demo | `0` |
| `WEBHOOK_SECRET` | Webhook authentication | Disabled |
| `POLL_SECONDS` | TMS polling interval | `300` |
| `START_BATCH` | Maximum new conversations per poll | `50` |
| `REMINDER_MINUTES` | Reminder delay | `45` |
| `DB_PATH` | SQLite database location | `data/agent.db` |
| `LLM_PROVIDER` | Optional LLM provider | Disabled |
| `LLM_API_KEY` | Optional LLM authentication | Empty |
| `LLM_MODEL` | Optional LLM model | Empty |
| `LLM_BASE_URL` | Optional LLM endpoint | Empty |

Never commit real credentials, API keys or tokens to the repository.

## Instructions for Evaluators

The public demo is available at:

https://delivery-ndr-agent.onrender.com/demo

1. Open the demo.
2. Select a delivery.
3. Choose **Chat as customer**.
4. Enter a customer response and follow the conversation.

Example scenarios:

| Delivery Issue | Customer Message | Expected Result |
|---|---|---|
| Customer not reachable | `tomorrow evening`, followed by `yes` | Re-attempt booked |
| Cash not ready | `can I pay online`, followed by `yes` | Switched to prepaid |
| Refused at door | `cancel it`, followed by `yes` | Marked for return |
| Address problem | `Flat 302, Shanti Apartments, Sector 21, near SBI ATM, 560038`, followed by `yes` | Address updated |
| Any delivery | `STOP` | Customer opted out |

The private operations console is available at `/console` and requires the server-side `CONSOLE_TOKEN`. Do not publish or share this token publicly.

### Automated Evaluation Endpoints

Enable these endpoints by setting `ENABLE_EVAL_HOOKS=1`.

**Start a conversation**

```http
POST /api/eval/conversations
```

Request:

```json
{
  "awb": "AWB_NUMBER",
  "tms_api_key": "TMS_API_KEY"
}
```

**Send a customer message**

```http
POST /api/eval/conversations/{id}/messages
```

Request:

```json
{
  "text": "Tomorrow evening"
}
```

Both endpoints return conversation messages in the response.

## Testing

Run the test suite:

```bash
pytest -q
```

**Latest local test result (27 December 2026):**

- 114 tests passed
- 0 tests failed

The tests use mock TMS responses where applicable and do not require live network access.

### Additional Evaluation

| Evaluation | Result |
|---|---|
| 300 pilot samples before rule tuning | 195/300 (65%) |
| 300 pilot samples after rule tuning | 300/300 |
| 22 new paraphrases on first attempt | 7/22 (32%) |

The 300/300 result reflects performance on samples used during rule tuning and should not be interpreted as general accuracy on unseen conversations.

The LLM fallback has been tested against a stub rather than a live LLM provider.

Run the evaluation script:

```bash
python -m scripts.eval_conversations sample_conversations.jsonl --message-inr 0.136
```

The pilot dataset is not included in this repository.

For additional checks:

```bash
python -m scripts.live_smoke
python -m scripts.verify_deploy <app-url>
```

## Deployment

The project includes:

- `Dockerfile` for containerization.
- `render.yaml` for Render deployment configuration.
- Environment-based configuration for secrets and application settings.

Configure the required environment variables in the deployment platform.

For production use, configure a persistent database disk and an always-on service.

## Feature Implementation Status

| Requirement | Status |
|---|---|
| M1 – Discovery documentation | Completed |
| M2 – TMS integration | Completed |
| M3 – Conversation agent | Partially completed |
| M4 – Write-back and timeline | Completed |
| M5 – Operations console | Completed |
| M6 – Safety features | Partially completed |
| Evaluation harness | Completed |
| Per-brand configuration | Completed |
| Pincode validation | Completed |
| Hindi and Tamil support | Completed |
| Voice calling | Not implemented |

## Known Limitations

- Render's free service sleeps when idle, affecting polling and reminders.
- Without persistent storage, SQLite data, including opt-out records, can be lost on restart.
- PII masking uses pattern-based detection and may not identify every unusual address format.
- The public demo operates on sandbox data only and should never be enabled with real customer data.
- TMS API keys are stored in SQLite without encryption.
- The 30 requests-per-minute limit can delay operations under heavy load.
- The application currently uses a single process; rate limiting and locks are in memory.
- Pincode-to-city mapping is available only for a limited set of city prefixes.

## Development Approach

AI tools were used as supporting tools during development for implementation guidance, debugging, code refinement and documentation. The application was integrated, tested and deployed as part of the project development process.

## Future Improvements

- Improve language understanding for unfamiliar customer messages.
- Add persistent storage and stronger credential protection.
- Improve multilingual conversation handling.
- Add voice-based customer interaction.
- Improve scalability for multiple concurrent operations.

---

**Repository:** https://github.com/sireesha-m-5/delivery-ndr-agent

**Live Demo:** https://delivery-ndr-agent.onrender.com/demo
