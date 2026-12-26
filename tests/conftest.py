import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import nlu
from app.config import Settings
from app.main import create_app
from app.mock_tms import MockTMS
from app.tms import RateLimiter, TMSClient


async def no_sleep(_):
    pass


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    # Friday 25 Dec 2026, 10:00 IST (so 27 Dec is a Sunday)
    monkeypatch.setattr(nlu, "now_ist", lambda: datetime(2026, 12, 25, 10, 0, tzinfo=nlu.IST))


@pytest.fixture
def env():
    def make(mock=None, **mock_args):
        mock = mock or MockTMS(**mock_args)
        s = Settings()
        s.db_path, s.eval_hooks, s.console_token, s.llm_provider = ":memory:", True, "t", ""
        factory = lambda key: TMSClient("http://tms", key, transport=mock.transport(),
                                        limiter=RateLimiter(10_000), max_attempts=12, sleep=no_sleep)
        app = create_app(s, factory)
        http = TestClient(app)

        class E:
            tms, client, agent, db = mock, http, app.state.agent, app.state.db

            def start(self, awb):
                r = http.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "k"})
                assert r.status_code == 200, r.text
                self.cid = r.json()["conversation_id"]
                return r.json()["messages"]

            def say(self, text):
                r = http.post(f"/api/eval/conversations/{self.cid}/messages", json={"text": text})
                assert r.status_code == 200, r.text
                return " ".join(m["text"] for m in r.json()["messages"])
        return E()
    return make
