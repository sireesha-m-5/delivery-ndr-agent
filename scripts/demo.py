"""Runs the whole app against the in-memory mock TMS, seeded from an NDR events file. No network needed.
Usage: python -m scripts.demo path/to/ndr_events.jsonl   then open http://localhost:8000/console (token: demo)"""
import json, sys

import uvicorn

from app.config import Settings
from app.main import create_app
from app.mock_tms import MockTMS
from app.tms import RateLimiter, TMSClient

mock = MockTMS(fail_500=0.05)
for line in open(sys.argv[1], encoding="utf-8"):
    n = json.loads(line)
    mock.ndrs[n["awb"]] = {**n, "id": n["ndr_id"], "status": "open"}

s = Settings()
s.tms_key, s.console_token, s.console_token_generated = "demo-key", "demo", False
s.db_path, s.poll_seconds, s.eval_hooks = ":memory:", 0, True
app = create_app(s, lambda k: TMSClient("http://tms", k, transport=mock.transport(), limiter=RateLimiter(10 ** 6)))
uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
