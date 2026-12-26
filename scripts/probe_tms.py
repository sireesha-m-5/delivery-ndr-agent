"""Creates a sandbox tenant and saves sample responses, so field names can be checked against the code.
Run from the repo root:  python -m scripts.probe_tms   (names and phones are masked in the output file)"""
import json
import httpx

from app.config import Settings

base = Settings().tms_base
out = {}
with httpx.Client(base_url=base, timeout=20) as http:
    key = http.post("/v1/sandbox/tenants", json={"name": "probe"}).json()
    out["tenant_fields"] = list(key)
    token = next(v for k, v in key.items() if "key" in k.lower())
    print("TMS_API_KEY=" + token)
    http.headers["Authorization"] = f"Bearer {token}"
    out["ndr_list"] = http.get("/v1/ndr", params={"per_page": 2}).json()
    rows = out["ndr_list"].get("data") or out["ndr_list"].get("items") or []
    if rows:
        awb = rows[0]["awb"]
        out["shipment"] = http.get(f"/v1/shipments/{awb}").json()
        out["pincode"] = http.get("/v1/pincodes/411001").json()


def scrub(v, k=""):
    if isinstance(v, dict):
        return {a: scrub(b, a) for a, b in v.items()}
    if isinstance(v, list):
        return [scrub(x, k) for x in v[:3]]
    return "[masked]" if any(s in k.lower() for s in ("name", "phone", "line", "email", "address")) else v


with open("tms_samples.json", "w") as f:
    json.dump(scrub(out), f, indent=2, ensure_ascii=False)
print("wrote tms_samples.json")
