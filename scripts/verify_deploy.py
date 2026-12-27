"""Checks a deployed app end to end, using real sandbox records. It writes one re-attempt to the sandbox.
Usage: python -m scripts.verify_deploy https://your-app.onrender.com     (asks for the console token, hidden)"""
import getpass, sys, time
from datetime import datetime, timedelta, timezone

import httpx

app = sys.argv[1].rstrip("/")
token = getpass.getpass("Console token: ")
http = httpx.Client(base_url=app, timeout=120, headers={"x-console-token": token})


def check(label, response):
    if response.status_code >= 300:
        sys.exit(f"FAIL {label}: HTTP {response.status_code} {response.text[:300]}")
    print("PASS", label)
    return response.json()


job = check("pull request accepted", http.post("/api/console/poll"))
for _ in range(100):
    if job["state"] != "running":
        break
    time.sleep(3)
    job = http.get("/api/console/poll").json()
if job["state"] != "done":
    sys.exit(f"FAIL pull: {job['state']}: {job['message']}")
print("PASS pull:", job["message"])

rows = check("list conversations", http.get("/api/console/conversations", params={"status": "open"}))
row = next((r for r in rows if r["reason"] in ("unreachable", "future")), None)
if not row:
    sys.exit("STOP: no open 'unreachable' or 'future' chat left to test with")
chat = check(f"start chat for {row['awb']}", http.post("/api/console/start", json={"awb": row["awb"]}))
print("     customer link:", app + chat["chat_path"])
if http.get(chat["chat_path"]).status_code != 200:
    sys.exit("FAIL customer chat page did not open")
print("PASS customer chat page opens")

day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() + timedelta(days=1)
if day.weekday() == 6:
    day += timedelta(days=1)
for text in (f"{day.strftime('%A')} evening", "yes"):
    out = check(f"customer says '{text}'", http.post(f"/api/chat/{chat['id']}/messages", json={"text": text}))
    print("     agent:", " ".join(m["text"] for m in out["messages"]))

detail = check("read timeline", http.get(f"/api/console/conversations/{chat['id']}"))
writes = [e["detail"] for e in detail["timeline"] if e["type"] == "tms_write"]
if detail["outcome"] != "reattempt_scheduled" or not writes:
    sys.exit(f"FAIL TMS update not confirmed (outcome: {detail['outcome']})")
print("PASS TMS accepted the update:", writes[-1])
