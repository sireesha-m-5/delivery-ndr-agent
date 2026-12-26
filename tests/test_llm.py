import asyncio
import json

import httpx

from app import nlu
from app.config import Settings


def run(monkeypatch, text, answer):
    sent = []

    def handler(request):
        sent.append(request.content.decode())
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(nlu.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    s = Settings()
    s.llm_provider, s.llm_key = "openai", "k"
    u = asyncio.run(nlu.llm_understand(s, text, ["Asha Rao"], nlu.understand(text)))
    return u, "".join(sent)


def test_llm_fills_gaps_without_seeing_pii(monkeypatch):
    u, sent = run(monkeypatch, "Asha here 9876543210, I have had a change of heart", {"intent": "cancel"})
    assert u["intent"] == "cancel"
    assert "9876543210" not in sent and "Asha" not in sent


def test_addresses_are_never_sent(monkeypatch):
    _, sent = run(monkeypatch, "it is the blue gate on Gandhi Nagar main road", {"intent": "other"})
    assert sent == ""
