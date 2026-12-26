"""Paraphrases that are not in the pilot pack. Each line: message, expected understanding."""
from datetime import date

import pytest

from app import nlu

TODAY = date(2026, 12, 28)  # Monday
D1, D2 = date(2026, 12, 29), date(2026, 12, 30)
SLOT_CASES = [
    ("can you bring it tmrw after 6pm", D1, "evening"), ("Wednesday forenoon pls", D2, "morning"),
    ("send it on 30th around noon", D2, "afternoon"), ("kal 4 baje ke baad aana", D1, "evening"),
    ("parson sawere bhejo", D2, "morning"), ("कल सवेरे भेजना", D1, "morning"),
    ("परसों रात तक भेज दो", D2, "evening"), ("naalaiku saayandhiram anuppunga", D1, "evening"),
    ("நாளைக்கு காலையில கொண்டு வாங்க", D1, "morning"), ("day after, any time in the morning", D2, "morning"),
]
INTENT_CASES = [
    ("please call off the order", "cancel"), ("not interested anymore", "cancel"), ("mujhe nahi lena ye", "cancel"),
    ("order cancel kar dijiye", "cancel"), ("எனக்கு இது தேவையில்லை", "cancel"), ("मुझे ये पार्सल नहीं चाहिए", "cancel"),
    ("that order isn't mine", "not_ordered"), ("I haven't ordered anything", "not_ordered"),
    ("mera order nahi hai ye", "not_ordered"), ("यह मेरा ऑर्डर नहीं है", "not_ordered"),
    ("can I pay by card online", "prepaid"), ("gpay kar dunga", "prepaid"), ("मैं यूपीआई से पैसे दूँगा", "prepaid"),
    ("unsubscribe", "stop"), ("please stop texting me", "stop"), ("mujhe message mat bhejiye", "stop"),
    ("मुझे और संदेश न भेजें", "stop"), ("எனக்கு மெசேஜ் அனுப்ப வேண்டாம்", "stop"),
    ("I want my money back", "money"), ("कुछ कम करो तो लूँगा", "money"), ("thoda sasta karo", "money"),
    ("connect me to a person", "human"), ("kisi insaan se baat karao", "human"),
]


@pytest.mark.parametrize("text,day,slot", SLOT_CASES)
def test_slot(text, day, slot):
    u = nlu.understand(text, TODAY)
    assert (u["date"], u["slot"], u["intent"]) == (day, slot, None)


@pytest.mark.parametrize("text,intent", INTENT_CASES)
def test_intent(text, intent):
    assert nlu.understand(text, TODAY)["intent"] == intent


@pytest.mark.parametrize("text", ["haanji bilkul", "yes please", "correct hai", "சரிங்க", "जी हाँ", "ok done", "sahi hai ji"])
def test_yes(text):
    assert nlu.understand(text, TODAY)["yes"]


@pytest.mark.parametrize("text", ["nope", "galat hai", "वो गलत है", "இல்லை", "nahi ji"])
def test_no(text):
    u = nlu.understand(text, TODAY)
    assert u["no"] and not u["yes"]


@pytest.mark.parametrize("text", ["call me on 9876543210, I am at work", "9876543210"])
def test_phone_number_is_not_an_address(text):
    u = nlu.understand(text, TODAY)
    assert not u["looks_like_address"] and not u["line1"]
