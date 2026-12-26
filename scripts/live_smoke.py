"""First run against the real TMS sandbox: one conversation per reason code, then shows what the TMS recorded.
Run from the repo root:  python -m scripts.live_smoke   (creates its own sandbox key; takes a few minutes)"""
import asyncio, json
from datetime import timedelta

import httpx

from app import nlu
from app.agent import Agent
from app.config import Settings
from app.db import DB

SCRIPTS = {"CUSTOMER_NOT_REACHABLE": ["{day} evening", "yes"],
           "ADDRESS_ISSUE": ["Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038", "yes"],
           "CUSTOMER_REFUSED": ["I don't want it, cancel", "yes"],
           "COD_NOT_READY": ["can I pay online", "yes"],
           "FUTURE_DELIVERY_REQUESTED": ["STOP"]}


async def main():
    s = Settings()
    tenant = httpx.post(s.tms_base + "/v1/sandbox/tenants", json={"name": "smoke"}, timeout=30).json()
    key = next(v for k, v in tenant.items() if "key" in k.lower())
    agent = Agent(DB(":memory:"), s)
    day = nlu.now_ist().date() + timedelta(days=1)
    if day.weekday() == 6:
        day += timedelta(days=1)
    wanted = dict(SCRIPTS)
    async for ndr in agent.client(key).ndr_pages():
        turns = wanted.pop(ndr.get("reason_code"), None)
        if turns is None:
            continue
        print(f"\n=== {ndr['reason_code']} {ndr['awb']}  (NDR fields: {', '.join(ndr)})")
        c, out = await agent.start(ndr["awb"], key)
        print("agent:", *out)
        for t in turns:
            t = t.format(day=day.strftime("%A"))
            print("customer:", t)
            print("agent:", *await agent.handle(c["id"], t))
        for w in agent.db.run("SELECT action,status,attempts FROM writes WHERE awb=?", (ndr["awb"],)):
            print("write:", w)
        shipment = await agent.client(key).shipment(ndr["awb"])
        for k in ("customer", "address", "phone"):
            shipment.pop(k, None)
        print("TMS now says:", json.dumps(shipment, ensure_ascii=False)[:600])
        if not wanted:
            break
    if wanted:
        print("No NDR found for:", ", ".join(wanted))


asyncio.run(main())
