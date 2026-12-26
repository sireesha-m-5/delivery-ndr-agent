# Dellivery NDR agent

Reaches customers after a failed delivery, agrees the next step in their language, and writes it to the TMS.

```
TMS (webhook / polling) -> orchestrator + agent -> web chat
        ^                        |
        +--- idempotent writes <-+--> SQLite (conversations, timeline, outbox) -> ops console
```

## Run
```
pip install -r requirements.txt
export CONSOLE_TOKEN=choose-one TMS_API_KEY=... ENABLE_EVAL_HOOKS=1
uvicorn app.main:app --port 8000 --no-access-log
```
Console: `/console`. Customer chat: `/chat/{conversation_id}` (link shown in the console).
Tests: `pytest -q`. Config is listed in `.env.example`; per-brand rules in `config/brands.json`.

Get a sandbox key and check response field names: `python -m scripts.probe_tms`.

Webhook: set `WEBHOOK_SECRET`, then register `https://<your-app>/api/webhooks/tms/<secret>` with `POST /v1/webhooks`.

## Try it without the sandbox
`python -m scripts.demo path/to/ndr_events.jsonl`, then open `/console` (token `demo`).

## Check against the real sandbox (do this first)
`python -m scripts.live_smoke` runs one conversation per reason code and prints what the TMS recorded.

## Verify a deployment
`python -m scripts.verify_deploy https://your-app.onrender.com` pulls real NDRs, runs one chat and checks the TMS
accepted the re-attempt.

## Deploy
`render.yaml` and `Dockerfile` are included. Run **one instance**. Without a persistent disk (Render's free
plan), conversations and opt-outs are lost on restart, so attach a disk and set `DB_PATH` for real use.

## LLM fallback (strongly recommended)
Set `LLM_PROVIDER` (`anthropic` or `openai` for any OpenAI-compatible endpoint), `LLM_API_KEY`, `LLM_MODEL`.

## Evaluation
`python -m scripts.eval_conversations path/to/sample_conversations.jsonl --message-inr 0.136`

| Run (rules only, mock TMS) | Result |
|---|---|
| 300 pack samples, before reading them | 195/300 (65%) |
| 300 pack samples, after tuning on them | 300/300 |
| 22 fresh paraphrases, first try | 7/22 (32%) |

The 300/300 is **not** an estimate of accuracy on new conversations: the rules were written against those
samples. The fresh batch is closer. Its misses have since been added. The LLM path is tested only against a
stub, so its accuracy is unmeasured.

Cost: 893 messages for 183 rescues. At Rs 0.136 each (Meta's Rs 0.115 utility rate plus 18% GST) that is
about Rs 0.66 per rescue, before provider fees and LLM cost.

## Design choices
- **Replies are fixed templates.** The model never writes customer text, so it cannot promise money.
- **Rules first, LLM optional.** Works with no LLM key. The LLM only classifies messages the rules miss,
  with names, phones and numbers masked; messages with addresses are never sent.
- **Confirm before write.** Set `confirm_before_write` per brand.
- **Idempotency.** The key is derived from tenant, AWB, action, payload and change count, stored before the
  call, and reused on every retry. A newer request supersedes an older pending one.
- **Rate limit.** 30 requests/min per TMS key, so a busy key makes replies wait rather than fail.

## Public demo page
`PUBLIC_DEMO=1` serves `/demo`: anyone can open a delivery and chat as its customer, which writes to the sandbox.
Operator actions still need the console token. Never enable it with real customer data.

## Test hooks
`ENABLE_EVAL_HOOKS=1` enables `POST /api/eval/conversations` and `.../{id}/messages`.
They take no auth, as the spec defines them: enable only while being evaluated.

## Known limits
- `scripts/live_smoke.py` passed one case per reason code on the live sandbox.
- The sandbox gives no city for a pincode: it is derived for ten metro prefixes, otherwise flagged `check_city`.
- LLM accuracy unmeasured.
- Brand `tone` only changes the English/Hinglish greeting.
- TMS keys are stored unencrypted in SQLite.
- Voice calls (bonus) are not built.
