"""The two console buttons, using records shaped like the sandbox's (customer details nested)."""
import time

H = {"x-console-token": "t"}


def sandbox_shaped(e, awb, reason="CUSTOMER_NOT_REACHABLE"):
    e.tms.add(awb, reason=reason, customer={"name": "Test Customer", "phone": "9000000001", "preferred_language": None})
    for k in ("customer_name", "phone", "language"):
        e.tms.ndrs[awb].pop(k)


def count_gets(e):
    calls = []
    real = e.tms.handler
    e.tms.handler = lambda request: (calls.append(request.url.path), real(request))[1]
    return calls


def wait_for_poll(e):
    for _ in range(200):
        job = e.client.get("/api/console/poll", headers=H).json()
        if job["state"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("poll never finished")


def pollable(env, calls_out=None, **kw):
    """App with a TMS key, kept inside one event loop so background jobs can run."""
    mock_env = env(**kw)
    mock_env.agent.settings.tms_key = "k"
    mock_env.agent.settings.poll_seconds = 0  # only the button pulls, so counts are exact
    return mock_env


def test_pull_uses_no_shipment_calls_and_reports_counts(env):
    e = pollable(env)
    for i in range(60):
        sandbox_shaped(e, f"A{i}")
    calls = count_gets(e)  # must wrap before the client is created
    with e.client:
        e.client.post("/api/console/poll", headers=H)
        job = wait_for_poll(e)
    assert job["state"] == "done" and job["started"] == 50
    assert not [c for c in calls if c.startswith("/v1/shipments/")]
    assert len(calls) <= 5


def test_pull_with_nothing_open(env):
    e = pollable(env)
    with e.client:
        e.client.post("/api/console/poll", headers=H)
        job = wait_for_poll(e)
    assert job["state"] == "done" and job["found"] == 0 and "no open NDR" in job["message"]


def test_pull_reports_tms_failure(env):
    e = pollable(env, fail_500=1.0)
    with e.client:
        e.client.post("/api/console/poll", headers=H)
        job = wait_for_poll(e)
    assert job["state"] == "error" and "TMS" in job["message"]


def test_start_chat_returns_link_and_does_not_duplicate(env):
    e = pollable(env)
    sandbox_shaped(e, "A1")
    body = {"awb": " A1 "}
    first = e.client.post("/api/console/start", json=body, headers=H).json()
    again = e.client.post("/api/console/start", json=body, headers=H).json()
    assert first["chat_path"] == f"/chat/{first['id']}" and not first["existing"]
    assert again["id"] == first["id"] and again["existing"]
    assert e.client.get(first["chat_path"]).status_code == 200
    assert len(e.client.get(f"/api/chat/{first['id']}").json()["messages"]) == 1


def test_start_chat_errors_are_plain_text(env):
    e = pollable(env)
    for awb in ("", "bad awb!", "NOPE"):
        r = e.client.post("/api/console/start", json={"awb": awb}, headers=H)
        assert r.status_code >= 400 and isinstance(r.json()["detail"], str), r.text


def test_console_workflow_to_tms_write(env):
    e = pollable(env)
    sandbox_shaped(e, "A1")
    with e.client:
        e.client.post("/api/console/poll", headers=H)
        wait_for_poll(e)
        cid = e.client.get("/api/console/conversations", headers=H).json()[0]["id"]
        for text in ("monday evening", "yes"):
            e.client.post(f"/api/chat/{cid}/messages", json={"text": text})
        detail = e.client.get(f"/api/console/conversations/{cid}", headers=H).json()
    assert detail["outcome"] == "reattempt_scheduled"
    assert any(x["type"] == "tms_write" for x in detail["timeline"])
    assert [a for _, a, _ in e.tms.writes] == ["reattempt"]


def test_without_token_no_operator_actions(env):
    e = pollable(env)
    sandbox_shaped(e, "A1")
    cid = e.client.post("/api/console/start", json={"awb": "A1"}, headers=H).json()["id"]
    base = f"/api/console/conversations/{cid}"
    assert e.client.post(base + "/messages", json={"text": "hi"}).status_code == 401
    assert e.client.post(base + "/takeover").status_code == 401
    assert e.client.get("/api/console/conversations").status_code == 401
    assert e.client.post("/api/console/start", json={"awb": "A1"}).status_code == 401
    assert e.client.post("/api/eval/conversations", json={"awb": "A1"}).status_code == 400


def test_public_demo_lists_only_own_chats_without_pii(monkeypatch):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from app.mock_tms import MockTMS
    from app.tms import RateLimiter, TMSClient

    mock = MockTMS()
    mock.add("A1")
    mock.add("B1")

    def make(demo):
        s = Settings()
        s.db_path, s.tms_key, s.console_token, s.public_demo, s.eval_hooks = ":memory:", "k", "t", demo, True
        return TestClient(create_app(s, lambda k: TMSClient("http://tms", k, transport=mock.transport(),
                                                            limiter=RateLimiter(1000))))
    off = make(False)
    assert off.get("/api/demo/conversations").status_code == 404 and off.get("/demo").status_code == 404
    on = make(True)
    on.post("/api/console/start", json={"awb": "A1"}, headers=H)
    on.post("/api/eval/conversations", json={"awb": "B1", "tms_api_key": "someone-else"})
    rows = on.get("/api/demo/conversations").json()
    assert [r["awb"] for r in rows] == ["A1"]
    assert set(rows[0]) == {"awb", "reason", "language", "status", "outcome", "chat_path"}
    cid = rows[0]["chat_path"].split("/")[-1]
    assert on.post(f"/api/console/conversations/{cid}/takeover").status_code == 401
    assert on.post(f"/api/console/conversations/{cid}/messages", json={"text": "x"}).status_code == 401
