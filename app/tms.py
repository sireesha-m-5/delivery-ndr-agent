"""TMS client: rate limit, retries with backoff, pagination, idempotent writes."""
import asyncio, hashlib, logging, random, time, uuid
from collections import deque

import httpx

log = logging.getLogger("tms")


class TMSError(Exception):
    def __init__(self, message, status=None, retryable=True):
        super().__init__(message)
        self.status, self.retryable = status, retryable


class RateLimiter:
    """Sliding window: at most `limit` requests in any `window` seconds."""

    def __init__(self, limit=30, window=60.0, clock=time.monotonic, sleep=asyncio.sleep):
        self.limit, self.window, self.clock, self.sleep = limit, window, clock, sleep
        self.hits = deque()
        self.lock = asyncio.Lock()

    async def acquire(self):
        async with self.lock:
            while True:
                now = self.clock()
                while self.hits and now - self.hits[0] >= self.window:
                    self.hits.popleft()
                if len(self.hits) < self.limit:
                    self.hits.append(now)
                    return
                await self.sleep(self.window - (now - self.hits[0]))


def tenant_of(api_key):
    return hashlib.sha256(api_key.encode()).hexdigest()[:12]


class TMSClient:
    def __init__(self, base, api_key, transport=None, limiter=None, max_attempts=6, sleep=asyncio.sleep):
        self.limiter = limiter or RateLimiter()
        self.max_attempts, self.sleep = max_attempts, sleep
        self.http = httpx.AsyncClient(base_url=base, transport=transport, timeout=10,
                                      headers={"Authorization": f"Bearer {api_key}"})

    async def request(self, method, path, idempotency_key=None, **kw):
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        # A write without a key must not be retried: the first try may have succeeded.
        attempts = self.max_attempts if method == "GET" or idempotency_key else 1
        last = None
        for attempt in range(attempts):
            await self.limiter.acquire()
            delay = min(8.0, 0.5 * 2 ** attempt) * (0.5 + random.random() / 2)
            try:
                r = await self.http.request(method, path, headers=headers, **kw)
            except httpx.TransportError as e:  # includes a lost response after a successful write
                last = TMSError(f"network error: {type(e).__name__}")
            else:
                if r.status_code < 300:
                    try:
                        return r.json()
                    except ValueError:
                        return {}
                if r.status_code == 429:
                    try:
                        delay = float(r.headers.get("Retry-After", delay))
                    except ValueError:
                        pass
                    last = TMSError("rate limited", 429)
                elif r.status_code >= 500:
                    last = TMSError("server error", r.status_code)
                else:
                    # The response body is left out: it can echo names or addresses into logs.
                    raise TMSError(f"{method} {path} rejected", r.status_code, retryable=False)
            log.warning("%s %s attempt %d failed: %s", method, path, attempt + 1, last)
            if attempt + 1 < attempts:
                await self.sleep(delay)
        raise last

    async def ndr_pages(self, status="open", per_page=50):
        page = 1
        while page:
            body = await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page})
            for item in items_of(body):
                yield item
            page = body.get("next_page") if isinstance(body, dict) else None

    async def ndr_for(self, awb):
        body = await self.request("GET", "/v1/ndr", params={"awb": awb})
        matches = [i for i in items_of(body) if str(i.get("awb")) == str(awb)]
        if not matches:
            return None
        return next((m for m in matches if m.get("status") == "open"), matches[-1])

    async def shipment(self, awb):
        body = await self.request("GET", f"/v1/shipments/{awb}")
        return body.get("shipment") or body.get("data") or body

    async def pincode(self, pin):
        try:
            return await self.request("GET", f"/v1/pincodes/{pin}")
        except TMSError as e:
            if e.status == 404:
                return {"serviceable": False}
            raise

    async def write(self, awb, action, body, key=None):
        return await self.request("POST", f"/v1/shipments/{awb}/{action}",
                                  idempotency_key=key or str(uuid.uuid4()), json=body)


def items_of(body):
    if isinstance(body, list):
        return body
    for name in ("data", "items", "results", "events", "ndr", "ndrs"):
        if isinstance(body.get(name), list):
            return body[name]
    return [body] if body.get("awb") else []
