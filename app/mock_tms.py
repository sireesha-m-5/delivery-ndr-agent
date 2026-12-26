"""In-memory TMS that follows the sandbox docs, with fault injection. Response shapes are assumptions."""
import json, random

import httpx


class MockTMS:
    def __init__(self, fail_500=0.0, lose_response=0.0, seed=1):
        self.fail_500, self.lose_response = fail_500, lose_response
        self.rng = random.Random(seed)
        self.ndrs, self.writes, self.seen = {}, [], {}

    def add(self, awb, reason="CUSTOMER_UNREACHABLE", language="en", **extra):
        self.ndrs[awb] = {"id": f"ndr_{awb}", "awb": awb, "reason_code": reason, "language": language,
                          "status": "open", "customer_name": "Asha Rao", "phone": "9876543210",
                          "address": {"line1": "12 MG Road", "city": "Pune", "pincode": "411001"}, **extra}

    def handler(self, request):
        path, params = request.url.path, dict(request.url.params)
        if self.rng.random() < self.fail_500:
            return httpx.Response(500)
        if request.method == "GET":
            if path == "/v1/ndr":
                rows = [n for n in self.ndrs.values()
                        if params.get("awb") in (None, n["awb"]) and params.get("status") in (None, n["status"])]
                page, per = int(params.get("page", 1)), int(params.get("per_page", 50))
                more = page * per < len(rows)
                return httpx.Response(200, json={"data": rows[(page - 1) * per: page * per],
                                                 "next_page": page + 1 if more else None})
            if path.startswith("/v1/pincodes/"):
                pin = path.rsplit("/", 1)[1]
                return httpx.Response(200, json={"pincode": pin, "serviceable": not pin.startswith("9")})
            if path.startswith("/v1/shipments/"):
                awb = path.rsplit("/", 1)[1]
                return httpx.Response(200, json=self.ndrs[awb]) if awb in self.ndrs else httpx.Response(404)
        if request.method == "POST" and path.startswith("/v1/shipments/"):
            _, _, _, awb, action = path.split("/")
            key = request.headers.get("Idempotency-Key")
            if not (key and key in self.seen):
                self.writes.append((awb, action, json.loads(request.content or b"{}")))
                if key:
                    self.seen[key] = True
            if self.rng.random() < self.lose_response:
                raise httpx.ReadTimeout("response lost", request=request)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    def transport(self):
        return httpx.MockTransport(self.handler)
