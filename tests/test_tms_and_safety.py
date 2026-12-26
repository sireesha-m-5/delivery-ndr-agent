import asyncio

from app import nlu
from app.mock_tms import MockTMS
from app.pii import mask
from app.tms import RateLimiter, TMSClient


def test_rate_limiter_holds_the_31st_request():
    now = [0.0]

    async def sleep(s):
        now[0] += s

    async def run():
        limiter = RateLimiter(30, 60, clock=lambda: now[0], sleep=sleep)
        for _ in range(31):
            await limiter.acquire()
    asyncio.run(run())
    assert now[0] >= 60


def test_pagination_through_failures():
    mock = MockTMS(fail_500=0.3)
    for i in range(120):
        mock.add(f"A{i}")

    async def sleep(_):
        pass

    async def run():
        c = TMSClient("http://tms", "k", transport=mock.transport(), limiter=RateLimiter(1000),
                      max_attempts=12, sleep=sleep)
        return [n["awb"] async for n in c.ndr_pages()]
    assert len(set(asyncio.run(run()))) == 120


def test_masking():
    out = mask("Asha Rao 98765 43210 asha@x.com pin 411001 Bearer abc123", ["Asha Rao"])
    for secret in ("Asha", "43210", "asha@", "411001", "abc123"):
        assert secret not in out


def test_address_numbers_are_not_dates():
    u = nlu.understand("Flat 4, 2nd floor, MG Road, 411001")
    assert u["date"] is None and u["looks_like_address"]
