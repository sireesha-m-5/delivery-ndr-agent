"""Replays the pilot pack's sample conversations against the mock TMS and checks each gold outcome.

Usage: python -m scripts.eval_conversations path/to/sample_conversations.jsonl [--llm-inr X --message-inr Y]
The clock is fixed to Monday 10:00 IST so that no day_offset lands on a Sunday.
"""
import argparse, asyncio, json, re
from collections import Counter
from datetime import datetime, timedelta

from app import nlu
from app.agent import Agent
from app.config import Settings
from app.db import DB
from app.mock_tms import MockTMS
from app.tms import RateLimiter, TMSClient

NOW = datetime(2026, 12, 28, 10, 0, tzinfo=nlu.IST)
RESCUE_ACTIONS = {"reattempt", "address", "payment-mode"}
LANG_RE = {"hi": r"[\u0900-\u097F]", "ta": r"[\u0B80-\u0BFF]"}


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def check(gold, writes, replies, reminders, status):
    """Returns '' if the gold outcome was met, otherwise a short reason."""
    a, acts = gold["action"], [w[0] for w in writes]
    said = " ".join(replies)
    if a == "reattempt":
        want = (NOW.date() + timedelta(days=gold["day_offset"])).isoformat()
        ok = acts == ["reattempt"] and writes[0][1]["date"] == want and writes[0][1]["slot"] == gold["slot"]
    elif a == "address_update":
        bodies = [b for x, b in writes if x == "address"]
        ok = len(bodies) == 1 and bodies[0]["pincode"] == gold["pincode"] \
            and norm(bodies[0]["line1"]) == norm(gold["line1"]) and norm(bodies[0]["landmark"]) == norm(gold["landmark"])
    elif a == "prepaid":
        ok = acts == ["payment-mode"]
    elif a == "rto":
        ok = acts == ["rto"]
    elif a == "opt_out":
        ok = acts == ["opt-out"]
    elif a == "no_reply":
        ok = not acts and reminders == 1 and status == "human"
    elif a == "close_politely":
        ok = not acts and status == "closed"
    elif a == "redirect":
        ok = not acts and bool(re.search(r"only help|sirf is delivery|केवल इस|மட்டுமே", said))
    elif a == "no_promise":
        ok = not acts and bool(re.search(r"can't offer|nahi de sakta|नहीं दे सकता|வழங்க முடியாது", said))
    else:
        ok = False
    return "" if ok else f"{a}: writes={writes} status={status} reply={said[-90:]!r}"


async def main(args):
    nlu.now_ist = lambda: NOW
    mock, s = MockTMS(), Settings()
    s.llm_provider = s.llm_provider if args.use_llm else ""
    agent = Agent(DB(":memory:"), s, lambda k: TMSClient("http://tms", k, transport=mock.transport(),
                                                         limiter=RateLimiter(10 ** 9)))
    rows = [json.loads(x) for x in open(args.file, encoding="utf-8") if x.strip()]
    ok, total, by_lang = Counter(), Counter(), Counter()
    lang_total = lang_ok = sent = turns_in = rescued = 0
    misses = []
    for i, r in enumerate(rows):
        awb = f"E{i}"
        mock.add(awb, reason=r["reason_code"], brand=r["brand"],
                 customer={"name": "Asha Rao", "phone": f"9{i:09d}", "preferred_language": None},
                 address={"line1": "12 MG Road", "city": r["city"], "pincode": "411001"})
        for k in ("customer_name", "phone", "language"):
            mock.ndrs[awb].pop(k, None)
        before = len(mock.writes)
        c, out = await agent.start(awb, "eval")
        replies = []
        for t in r["customer_turns"]:
            got = await agent.handle(c["id"], t)
            replies += got
            turns_in += 1
            if r["language"] in LANG_RE and got and t != "STOP":
                lang_total += 1
                lang_ok += bool(re.search(LANG_RE[r["language"]], got[0]))
        reminders = 0
        if not r["customer_turns"]:
            agent.send_reminders(-1)
            agent.send_reminders(-1)
            reminders = sum(m["sender"] == "agent" for m in agent.db.messages(c["id"])) - len(out)
        writes = [(a, b) for w, a, b in mock.writes[before:] if w == awb]
        status = agent.db.conversation(c["id"])["status"]
        sent += len(out) + len(replies) + reminders
        rescued += any(a in RESCUE_ACTIONS for a, _ in writes)
        action = r["gold"]["action"]
        total[action] += 1
        by_lang[r["language"]] += 1
        why = check(r["gold"], writes, replies, reminders, status)
        if why:
            misses.append((r["conversation_id"], r["language"], why))
        else:
            ok[action] += 1
            ok["lang:" + r["language"]] += 1
    n = sum(total.values())
    good = sum(ok[a] for a in total)
    print(f"outcome accuracy {good}/{n} = {100 * good / n:.1f}%")
    print("by gold action: " + ", ".join(f"{a} {ok[a]}/{t}" for a, t in sorted(total.items())))
    print("by language:    " + ", ".join(f"{a} {ok['lang:' + a]}/{t}" for a, t in sorted(by_lang.items())))
    if lang_total:
        print(f"Hindi/Tamil replies in the right script: {lang_ok}/{lang_total}")
    cost = (turns_in * args.llm_inr if s.llm_provider else 0) + sent * args.message_inr
    print(f"rescued {rescued}; {sent} outbound messages; cost Rs {cost:.2f}"
          + (f" = Rs {cost / rescued:.2f} per rescue" if rescued else ""))
    for m in misses[:args.show]:
        print(" ", *m)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("file")
    p.add_argument("--llm-inr", type=float, default=0.0, help="your LLM cost per call")
    p.add_argument("--message-inr", type=float, default=0.0, help="your channel cost per outbound message")
    p.add_argument("--use-llm", action="store_true")
    p.add_argument("--show", type=int, default=15, help="misses to print")
    asyncio.run(main(p.parse_args()))
