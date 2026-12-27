"""The brief's two test hooks, exactly as specified, and the privacy rules around them."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import nlu
from app.config import Settings
from app.main import create_app


def test_hook_request_and_response_shapes(env):
    e = env()
    e.tms.add("A1")
    r = e.client.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "k"})
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "messages"}
    assert set(r.json()["messages"][0]) == {"text"}
    r = e.client.post(f"/api/eval/conversations/{r.json()['conversation_id']}/messages", json={"text": "hello"})
    assert r.status_code == 200 and set(r.json()) == {"messages"}
    assert all(set(m) == {"text"} for m in r.json()["messages"])


def test_hooks_are_absent_when_disabled():
    s = Settings()
    s.db_path, s.eval_hooks = ":memory:", False
    http = TestClient(create_app(s))
    assert http.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "k"}).status_code == 404
    assert http.post("/api/eval/conversations/x/messages", json={"text": "hi"}).status_code == 404


@pytest.mark.parametrize("reason,text", [("ADDRESS_ISSUE", "Koramangala wala ghar"),
                                         ("CUSTOMER_NOT_REACHABLE", "deliver to Koramangala instead"),
                                         ("CUSTOMER_NOT_REACHABLE", "ghar Indiranagar mein hai ab")])
def test_location_messages_never_reach_the_model(env, monkeypatch, reason, text):
    sent = []

    class Spy:
        def __init__(self, **kw):
            sent.append(1)
    e = env()
    e.tms.add("A1", reason=reason)
    e.start("A1")
    e.agent.settings.llm_provider, e.agent.settings.llm_key = "openai", "k"
    monkeypatch.setattr(nlu.httpx, "AsyncClient", Spy)
    asyncio.run(e.agent.handle(e.cid, text))
    assert not sent
