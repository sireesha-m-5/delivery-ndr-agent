import pytest


def actions(e):
    return [(a, b) for _, a, b in e.tms.writes]


@pytest.mark.parametrize("message,yes,day,slot", [
    ("please deliver tomorrow evening", "yes", "2026-12-26", "evening"),
    ("kal subah bhej do", "haan", "2026-12-26", "morning"),
    ("कल शाम को भेज दीजिए", "हाँ", "2026-12-26", "evening"),
    ("நாளை காலை அனுப்புங்கள்", "ஆம்", "2026-12-26", "morning"),
    ("aaj nahi, parso dopahar", "ok", None, None),  # parso is Sunday here
    ("monday 11 am", "sari", "2026-12-28", "morning"),
])
def test_reschedule(env, message, yes, day, slot):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say(message)
    assert not e.tms.writes, "nothing is written before the customer confirms"
    e.say(yes)
    if day is None:
        assert not e.tms.writes
    else:
        assert [(a, b["date"], b["slot"]) for a, b in actions(e)] == [("reattempt", day, slot)]


def test_date_then_time(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    assert "morning" in e.say("tomorrow")
    e.say("evening")
    e.say("yes")
    assert actions(e)[0][1]["slot"] == "evening"


def test_change_before_confirming(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say("tomorrow morning")
    assert "evening" in e.say("no, evening")
    e.say("yes")
    assert len(e.tms.writes) == 1 and e.tms.writes[0][2]["slot"] == "evening"


def test_repeat_yes_does_not_double_book(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    for text in ("tomorrow evening", "yes", "yes", "tomorrow evening", "yes"):
        e.say(text)
    assert len(e.tms.writes) == 1


@pytest.mark.parametrize("seed", range(5))
def test_lost_responses_and_500s(env, seed):
    e = env(fail_500=0.3, lose_response=0.5, seed=seed)
    e.tms.add("A1")
    e.start("A1")
    e.say("tomorrow evening")
    e.say("yes")
    assert len(e.tms.writes) == 1


def test_address_with_pincode_then_slot(env):
    e = env()
    e.tms.add("A1", reason="ADDRESS_INCOMPLETE")
    e.start("A1")
    assert "411045" in e.say("Flat 4, Green Park, Baner Road, near SBI ATM, 411045")
    e.say("yes")
    e.say("tomorrow morning")
    e.say("yes")
    assert [a for a, _ in actions(e)] == ["address", "reattempt"]
    body = actions(e)[0][1]
    assert body["pincode"] == "411045" and body["landmark"] == "SBI ATM"


def test_unserviceable_pincode(env):
    e = env()
    e.tms.add("A1", reason="WRONG_ADDRESS")
    e.start("A1")
    assert "999999" in e.say("House 3, Hill Road, 999999")
    assert not e.tms.writes


@pytest.mark.parametrize("text,reason", [("cancel it", "customer_refused"), ("nahi chahiye", "customer_refused"),
                                         ("I never ordered this", "not_ordered"), ("வேண்டாம்", "customer_refused")])
def test_rto(env, text, reason):
    e = env()
    e.tms.add("A1", reason="CUSTOMER_REFUSED")
    e.start("A1")
    e.say(text)
    assert not e.tms.writes
    e.say("yes")
    assert actions(e) == [("rto", {"reason": reason})]


def test_prepaid(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say("I will pay online by UPI")
    e.say("yes")
    assert actions(e) == [("payment-mode", {"mode": "prepaid"})]


@pytest.mark.parametrize("text", ["STOP", "stop messaging me", "message mat karo", "मैसेज मत करो"])
def test_stop(env, text):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say(text)
    assert actions(e) == [("opt-out", {})]
    assert e.say("hello") == ""
    assert e.start("A1") == []  # never messaged again


def test_bus_stop_is_not_opt_out(env):
    e = env()
    e.tms.add("A1", reason="ADDRESS_INCOMPLETE")
    e.start("A1")
    e.say("near the bus stop")
    assert all(a != "opt-out" for a, _ in actions(e))


def test_no_refund_promise_and_abuse(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    assert "can't offer refunds" in e.say("give me a discount")
    assert "close this chat" in e.say("you idiot")
    assert not e.tms.writes


def test_failed_write_is_retried_later(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say("tomorrow evening")
    e.tms.fail_500 = 1.0
    assert "noted" in e.say("yes")
    e.tms.fail_500 = 0.0
    import asyncio
    asyncio.run(e.agent.retry_pending())
    assert len(e.tms.writes) == 1


def test_one_reminder_only(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    assert e.agent.send_reminders(-1) == 1
    assert e.agent.send_reminders(-1) == 0


def test_console(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    h = {"x-console-token": "t"}
    assert e.client.get("/api/console/metrics").status_code == 401
    assert e.client.get("/api/console/metrics", headers=h).json()["contacted"] == 1
    e.client.post(f"/api/console/conversations/{e.cid}/takeover", headers=h)
    assert e.say("tomorrow evening") == ""
    assert e.client.post(f"/api/console/conversations/{e.cid}/messages", json={"text": "Hi"}, headers=h).status_code == 200
    detail = e.client.get(f"/api/console/conversations/{e.cid}", headers=h).json()
    assert detail["phone"] == "******3210" and detail["timeline"]


@pytest.mark.parametrize("text", ["don't cancel", "cancel mat karo", "I don't want it today, send tomorrow evening"])
def test_not_a_cancellation(env, text):
    e = env()
    e.tms.add("A1", reason="CUSTOMER_REFUSED")
    e.start("A1")
    assert "cancel this order" not in e.say(text)


def test_stray_yes_word_does_not_confirm(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say("tomorrow morning")
    e.say("I am standing right outside the office building today waiting")
    assert not e.tms.writes


def test_late_retry_cannot_override_newer_slot(env):
    import asyncio
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say("tomorrow morning")
    e.tms.fail_500 = 1.0
    e.say("yes")
    e.tms.fail_500 = 0.0
    e.say("monday evening")
    e.say("yes")
    asyncio.run(e.agent.retry_pending())
    assert [b["slot"] for _, _, b in e.tms.writes] == ["evening"]


@pytest.mark.parametrize("code,word", [("COD_NOT_READY", "pay online"), ("FUTURE_DELIVERY_REQUESTED", "come later")])
def test_opening_matches_reason(env, code, word):
    e = env()
    e.tms.add("A1", reason=code)
    assert word in e.start("A1")[0]["text"]


def test_sandbox_record_shape(env):
    e = env()
    e.tms.add("A1", reason="CUSTOMER_REFUSED", courier_remark="Customer says not ordered",
              customer={"name": "Test Customer", "phone": "9000000001", "preferred_language": "hi"})
    for k in ("customer_name", "phone", "language"):
        e.tms.ndrs["A1"].pop(k)
    text = e.start("A1")[0]["text"]
    assert "Test" in text and "नहीं किया" in text


@pytest.mark.parametrize("text", ["आज मैच कौन जीता?", "Aaj match kaun jeeta?", "What is the cricket score today?"])
def test_off_topic_date_is_not_a_slot(env, text):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.say(text)
    e.say("yes")
    assert not e.tms.writes


def test_silent_customer_goes_to_ops(env):
    e = env()
    e.tms.add("A1")
    e.start("A1")
    e.agent.send_reminders(-1)
    e.agent.send_reminders(-1)
    c = e.db.conversation(e.cid)
    assert c["status"] == "human" and "no_reply" in c["data"]["flags"]


@pytest.mark.parametrize("pin,city,flagged", [("560038", "Bengaluru", False), ("411045", "Pune", False),
                                              ("781001", "Pune", True)])
def test_city_follows_new_pincode(env, pin, city, flagged):
    e = env()
    e.tms.add("A1", reason="ADDRESS_ISSUE")  # order on file: Pune 411001
    e.start("A1")
    e.say(f"Flat 4, Green Park, MG Road, {pin}")
    e.say("yes")
    assert actions(e)[0][1]["city"] == city
    assert ("check_city" in e.db.conversation(e.cid)["data"]["flags"]) == flagged
