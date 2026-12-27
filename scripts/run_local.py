"""Runs the app on your computer against the real TMS sandbox, so you can check it before pushing.
From the project folder:  python -m scripts.run_local      (stop with Ctrl+C)"""
import os
import sys
import time

import httpx
import uvicorn

base = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")


def new_key():
    for _ in range(8):  # the sandbox fails at random
        try:
            r = httpx.post(base + "/v1/sandbox/tenants", json={"name": "local"}, timeout=30)
            if r.status_code < 300:
                return next(v for k, v in r.json().items() if "key" in k.lower())
        except httpx.TransportError:
            pass
        time.sleep(3)
    sys.exit("The TMS sandbox is not answering. Try again in a minute.")


os.environ.setdefault("CONSOLE_TOKEN", "local")
os.environ.setdefault("PUBLIC_DEMO", "1")
os.environ.setdefault("ENABLE_EVAL_HOOKS", "1")
os.environ.setdefault("DB_PATH", ":memory:")  # a fresh start every run
if not os.getenv("TMS_API_KEY"):
    os.environ["TMS_API_KEY"] = new_key()

print("\n  Demo page:  http://localhost:8000/demo"
      f"\n  Console:    http://localhost:8000/console   (token: {os.environ['CONSOLE_TOKEN']})"
      "\n  Chats appear a few seconds after start.\n", flush=True)
uvicorn.run("app.main:app", host="127.0.0.1", port=8000, access_log=False)
