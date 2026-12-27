# Architecture

## Overview
```mermaid
flowchart LR
  TMS[(TMS sandbox)] -- poll / webhook --> ORCH[Orchestrator<br/>app/main.py]
  ORCH --> AGENT[Agent state machine<br/>app/agent.py]
  CUST[Customer chat] <--> ORCH
  OPS[Ops console] <--> ORCH
  AGENT --> NLU[Rules<br/>app/nlu.py]
  NLU -. only if rules miss .-> LLM[Optional LLM]
  AGENT --> TPL[Reply templates<br/>app/replies.py]
  AGENT --> CLIENT[TMS client<br/>app/tms.py] --> TMS
  AGENT --> DB[(SQLite<br/>app/db.py)]
```

## Components
| Part | File | Responsibility |
|---|---|---|
| Web app and orchestrator | `app/main.py` | routes, auth, polling, webhook, background worker |
| Agent | `app/agent.py` | conversation state, outcomes, write-backs, reminders |
| Understanding | `app/nlu.py` | intent, date, slot, address, language; LLM fallback |
| Replies | `app/replies.py` | every customer-facing sentence, in four languages |
| TMS client | `app/tms.py` | rate limit, retries, pagination, idempotency header |
| Storage | `app/db.py` | SQLite tables |
| Privacy | `app/pii.py` | masking for logs and LLM input |
| Settings | `app/config.py`, `config/brands.json` | environment and per-brand rules |
| Frontend | `app/static/chat.html`, `console.html`, `demo.html` | plain HTML and JavaScript that poll the API |

## Customer interaction
```mermaid
sequenceDiagram
  participant T as TMS
  participant A as Agent
  participant C as Customer
  A->>T: GET /v1/ndr
  A->>C: opening message for the failure reason
  C->>A: "kal shaam ko bhej do"
  A->>C: confirm date and slot
  C->>A: "haan"
  A->>T: POST /v1/shipments/{awb}/reattempt (Idempotency-Key)
  T-->>A: success
  A->>C: booked
```

## Agent workflow
```mermaid
stateDiagram-v2
  [*] --> open: opening message
  open --> awaiting: next step proposed
  awaiting --> open: customer says no or changes it
  awaiting --> closed: confirmed and written
  open --> closed: STOP or abuse
  open --> human: asks for a person, takeover, or silent after reminder
  awaiting --> human
  human --> open: handed back
  closed --> awaiting: customer asks for a change
```
An address update or a pending write can return the chat to `open` to collect a delivery slot or to retry.

**Failure reasons:** `unreachable`, `address`, `refused`, `not_ordered`, `cod`, `future`, derived from the
TMS reason code and courier remark.

## Understanding and LLM fallback
Rules run first. The LLM is called only if a provider is configured and the rules found no intent, no yes/no
and not both date and slot. It returns JSON with intent, date and slot; it never writes customer text and its
suggestions still need the customer's confirmation. It is skipped for address chats and location-like
messages. Phone numbers, emails, long numbers and the name are masked. If the call fails, the rule result is
used.

## Tool names and responsibilities
The brief names no agent tools, and the LLM does not call tools. The agent performs a fixed set of TMS actions:

| Action | TMS call | When |
|---|---|---|
| reattempt | `POST /v1/shipments/{awb}/reattempt` `{date, slot, note}` | slot confirmed |
| address | `POST /v1/shipments/{awb}/address` `{line1, landmark, city, pincode}` | address confirmed |
| prepaid | `POST /v1/shipments/{awb}/payment-mode` `{mode}` | switch confirmed |
| rto | `POST /v1/shipments/{awb}/rto` `{reason}` | cancellation confirmed |
| opt-out | `POST /v1/shipments/{awb}/opt-out` | customer sends STOP (no confirmation) |

Reads: `GET /v1/ndr` (paginated, or `?awb=`), `GET /v1/shipments/{awb}` (only if the NDR lacks name or
address), `GET /v1/pincodes/{pincode}`.

## Reliability
- **Rate limit:** sliding window of 30 requests per minute per key.
- **Retries:** exponential backoff on network errors and 5xx; `Retry-After` on 429.
- **Idempotency:** key derived from tenant, AWB, action, payload and change count, saved before the call and
  reused on every retry. An identical completed write is not sent again. A newer request supersedes an older
  pending one. A worker retries pending writes.

## Data model
```mermaid
erDiagram
  conversations ||--o{ messages : "messages.cid"
  conversations ||--o{ writes : "writes.cid"
  conversations }o--o{ timeline : "tenant + awb"
  conversations {
    text id PK
    text tenant
    text api_key
    text awb
    text status
    text outcome
    text reason
    text language
    text brand
    text data "JSON: name, phone, address, pending step, flags"
    real created
    real updated
    real resolved_at
    int reminded
  }
  messages { int id PK
    text cid
    text sender "agent, customer, operator"
    text text
    real ts }
  timeline { int id PK
    text tenant
    text awb
    text type
    text detail
    real ts }
  writes { text key PK
    text cid
    text tenant
    text awb
    text action
    text body
    text status "pending, done, failed, superseded"
    int attempts
    real ts }
  optouts { text tenant PK
    text contact PK "hash of phone" }
```
Relationships are by value; SQLite foreign keys are not declared. `tenant` is a hash of the TMS key.

## HTTP API
| Method and path | Access | Purpose |
|---|---|---|
| `POST /api/eval/conversations` | flag; caller's TMS key | start a conversation |
| `POST /api/eval/conversations/{id}/messages` | flag; conversation id | send one customer message |
| `GET /chat/{id}`, `GET`/`POST /api/chat/{id}`(`/messages`) | conversation id | customer chat |
| `GET /demo`, `GET /api/demo/conversations` | public, flag | demo list |
| `GET /console` | public page, no data | console shell |
| `GET /api/console/conversations` (filters `status, outcome, reason, language, q`) | token | list |
| `GET /api/console/conversations/{id}` | token | messages and timeline |
| `GET /api/console/metrics` | token | contacted, resolved, rescued %, time to resolve |
| `POST /api/console/conversations/{id}/takeover` (`?release=true`) | token | take over or hand back |
| `POST /api/console/conversations/{id}/messages` | token | operator reply |
| `POST /api/console/start` `{awb}` | token | start or retrieve a chat |
| `POST`/`GET /api/console/poll` | token | pull NDRs in the background; status |
| `POST /api/webhooks/tms/{secret}` | secret path | `ndr.created` events |
| `GET /` | public | redirect to `/demo` or `/console` |

FastAPI also serves its schema at `/docs` and `/openapi.json`.

## Security and authentication
- Console calls need the `x-console-token` header, compared in constant time. The browser keeps it for the tab.
- A conversation id is a random bearer credential for that chat. With `PUBLIC_DEMO=1` the ids of the server's
  own sandbox chats are published on purpose.
- The start hook never falls back to the server's TMS key.
- Customer text is inserted with `textContent`. Secrets come from environment variables.
- Logs pass through a masking filter; TMS error bodies are not logged; run without access logs.
- STOP is recorded locally (hashed phone) and sent to the TMS; operators cannot message opted-out customers.

## Deployment
```mermaid
flowchart LR
  GH[GitHub main] --> R[Render: one Docker web service]
  ENV[Environment variables] --> R
  R --> U[Uvicorn + FastAPI + background worker]
  U --> S[(SQLite on local disk)]
  U --> T[(TMS sandbox)]
```

## Choices and trade-offs
| Choice | Benefit | Cost |
|---|---|---|
| Templates, not generated replies | no invented promises | less natural |
| Rules first | works without an LLM, cheap, predictable | weak on new phrasing |
| Confirm before write | prevents wrong actions | one extra message |
| SQLite, one process | simple to run | no scaling; needs a persistent disk |
| Polling pages | few dependencies | not instant |

## Limitations and next steps
See the README. Next: persistent database, shared rate limiter, real WhatsApp channel, LLM accuracy
evaluation, encrypted keys, delivery-outcome tracking with a control group, voice call.
