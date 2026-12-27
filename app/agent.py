"""Conversation state machine. Understanding may be fuzzy; actions are not."""
import hashlib, json, logging, secrets, time
from datetime import date, timedelta

from . import nlu
from .config import brand_config
from .replies import SLOT_NAMES, reply
from .tms import TMSClient, TMSError, tenant_of

log = logging.getLogger("agent")
REASONS = [("not_ordered", ("NOT_ORDERED", "NOT ORDERED", "FAKE", "DID_NOT_ORDER")),
           ("cod", ("COD_NOT_READY", "NO_CASH")),
           ("future", ("FUTURE_DELIVERY", "COME_LATER")),
           ("address", ("ADDRESS", "PINCODE", "LOCATION")),
           ("refused", ("REFUS", "REJECT", "CANCEL")),
           ("unreachable", ("UNREACH", "NOT_REACH", "NOT REACH", "NO_ANSWER", "NOT_AVAILABLE", "PHONE", "UNAVAILABLE"))]
OPEN = ("open", "awaiting")
# The sandbox pincode lookup returns no city, so it is derived from the first three digits.
PIN_CITIES = {"110": "Delhi", "226": "Lucknow", "302": "Jaipur", "400": "Mumbai", "411": "Pune",
              "500": "Hyderabad", "560": "Bengaluru", "600": "Chennai", "641": "Coimbatore", "800": "Patna"}
TN_CITIES = {"Chennai", "Coimbatore", "Madurai", "Salem", "Tiruchirappalli"}
CONFIRM_KEY = {"reattempt": "confirm_slot", "address": "confirm_address", "rto": "confirm_cancel",
               "prepaid": "confirm_prepaid"}
OUTCOMES = {"reattempt": "reattempt_scheduled", "address": "address_updated", "rto": "rto_confirmed",
            "payment-mode": "prepaid", "opt-out": "opted_out"}


def reason_of(code):
    code = str(code or "").upper()
    return next((name for name, keys in REASONS if any(k in code for k in keys)), "unreachable")


def pick(d, *names, default=""):
    for n in names:
        if d.get(n):
            return d[n]
    return default


class Agent:
    def __init__(self, db, settings, client_factory=None):
        self.db, self.settings = db, settings
        self.factory = client_factory or (lambda key: TMSClient(settings.tms_base, key))
        self.clients = {}

    def client(self, api_key):
        if api_key not in self.clients:  # one limiter per key
            self.clients[api_key] = self.factory(api_key)
        return self.clients[api_key]

    # ---------- start ----------
    async def start(self, awb, api_key, ndr=None):
        tms, tenant = self.client(api_key), tenant_of(api_key)
        ndr = ndr or await tms.ndr_for(awb)
        if not ndr:
            raise LookupError("no NDR for that AWB")
        info = dict(ndr)
        address = pick(info, "address", "delivery_address", default=None)
        customer = info.get("customer") if isinstance(info.get("customer"), dict) else {}
        name = pick(info, "customer_name", "name", default=customer.get("name", ""))
        # Only call the shipment API if the NDR lacks something: each call costs 1 of 30 per minute.
        if not address or not name:
            try:
                ship = await tms.shipment(awb)
                info = {**ship, **{k: v for k, v in info.items() if v}}
                address = pick(info, "address", "delivery_address", default={})
                name = pick(info, "customer_name", "name")
            except TMSError as e:
                log.warning("shipment lookup failed: %s", e)
        customer = info.get("customer") if isinstance(info.get("customer"), dict) else customer
        name = name or customer.get("name", "")
        phone = pick(info, "phone", "customer_phone", default=customer.get("phone", ""))
        brand_id = str(pick(info, "brand_id", "brand", "brand_name", default="default"))
        cfg = brand_config(brand_id)
        city = str((address or {}).get("city", "") if isinstance(address, dict) else "")
        # Stated preference first; with none, Tamil Nadu cities open in Tamil. The first reply can switch it.
        lang = str(pick(info, "language", default=customer.get("preferred_language")
                        or ("ta" if city in TN_CITIES else "en"))).lower()
        lang = {"english": "en", "hindi": "hi", "tamil": "ta"}.get(lang, lang)
        lang = lang if lang in cfg["languages"] else "en"
        reason = reason_of(pick(info, "reason_code", "reason"))
        if "not ordered" in str(info.get("courier_remark", "")).lower():
            reason = "not_ordered"
        c = {"id": secrets.token_urlsafe(12), "tenant": tenant, "api_key": api_key, "awb": str(awb),
             "status": "open", "outcome": None, "reason": reason, "language": lang, "brand": brand_id,
             "created": time.time(), "resolved_at": None, "reminded": 0,
             "data": {"name": name, "phone": phone, "address": address if isinstance(address, dict) else {"line1": address or ""},
                      "pending": None, "slot": {}, "flags": []}}
        self.db.event(tenant, c["awb"], "ndr_received", reason)
        if self.opted_out(c):
            c["status"], c["outcome"] = "closed", "opted_out"
            self.db.event(tenant, c["awb"], "not_contacted", "customer opted out")
            self.db.save(c)
            return c, []
        brand_name = cfg["name"] if cfg["name"] != "the store" or brand_id == "default" else brand_id
        c["data"]["brand_name"] = brand_name
        text = reply(f"open_{reason}", lang, name=(name.split() or ["there"])[0], brand=brand_name, awb=awb)
        if cfg["tone"] == "formal":
            text = text.replace("Hi ", "Dear ", 1)
        self.send(c, text)
        self.db.save(c)
        return c, [text]

    def contact(self, c):
        return str(c["data"].get("phone") or c["awb"])

    def opted_out(self, c):
        hashed = hashlib.sha256(self.contact(c).encode()).hexdigest()
        return bool(self.db.one("SELECT 1 x FROM optouts WHERE tenant=? AND contact=?", (c["tenant"], hashed)))

    def send(self, c, text, sender="agent"):
        self.db.add_message(c["id"], sender, text)
        self.db.event(c["tenant"], c["awb"], f"{sender}_message")

    # ---------- writes ----------
    async def write(self, c, action, body):
        """True once the TMS has it. Same payload is never sent twice; retries reuse one key."""
        payload = json.dumps(body, sort_keys=True, ensure_ascii=False)
        done = self.db.run("SELECT body FROM writes WHERE tenant=? AND awb=? AND action=? AND status='done' ORDER BY ts",
                           (c["tenant"], c["awb"], action))
        if done and done[-1]["body"] == payload:
            return True
        key = hashlib.sha256(f"{c['tenant']}|{c['awb']}|{action}|{payload}|{len(done)}".encode()).hexdigest()
        # A newer request replaces any older one still waiting, so a late retry cannot overwrite it.
        self.db.run("UPDATE writes SET status='superseded' WHERE tenant=? AND awb=? AND action=? AND status='pending'",
                    (c["tenant"], c["awb"], action))
        self.db.run("INSERT OR IGNORE INTO writes(key,cid,tenant,awb,action,body,status,ts) VALUES(?,?,?,?,?,?,'pending',?)",
                    (key, c["id"], c["tenant"], c["awb"], action, payload, time.time()))
        return await self.flush(key, c["api_key"])

    async def flush(self, key, api_key):
        w = self.db.one("SELECT * FROM writes WHERE key=?", (key,))
        self.db.run("UPDATE writes SET attempts=attempts+1 WHERE key=?", (key,))
        try:
            await self.client(api_key).write(w["awb"], w["action"], json.loads(w["body"]), key=key)
        except TMSError as e:
            self.db.run("UPDATE writes SET status=? WHERE key=?", ("pending" if e.retryable else "failed", key))
            self.db.event(w["tenant"], w["awb"], "tms_write_failed", f"{w['action']} status={e.status}")
            return False
        self.db.run("UPDATE writes SET status='done', ts=? WHERE key=?", (time.time(), key))
        self.db.event(w["tenant"], w["awb"], "tms_write", f"{w['action']} {w['body']}")
        return True

    async def retry_pending(self):
        for w in self.db.run("SELECT key,cid FROM writes WHERE status='pending' AND attempts<20 ORDER BY ts"):
            c = self.db.conversation(w["cid"])
            row = self.db.one("SELECT status,action FROM writes WHERE key=?", (w["key"],))
            if c and row["status"] == "pending" and await self.flush(w["key"], c["api_key"]):
                c = self.db.conversation(w["cid"])
                if c["outcome"] != "opted_out":
                    c["outcome"] = OUTCOMES[row["action"]]
                    if row["action"] in ("reattempt", "rto") and c["status"] != "human":
                        c["status"], c["resolved_at"] = "closed", time.time()
                    self.db.save(c)

    # ---------- turn ----------
    async def handle(self, cid, text):
        c = self.db.conversation(cid)
        if not c:
            raise LookupError("unknown conversation")
        text = text.strip()[:1000]
        self.db.add_message(cid, "customer", text)
        self.db.event(c["tenant"], c["awb"], "customer_message")
        u = nlu.understand(text)
        # Address chats never go to the model: a reply there is likely to be an address.
        if not (c["reason"] == "address" or c["data"].get("partial_address")):
            u = await nlu.llm_understand(self.settings, text, [c["data"].get("name")], u)
        if u["language"] in brand_config(c["brand"])["languages"]:
            c["language"] = u["language"]
        out = []
        if u["intent"] == "stop":
            await self.opt_out(c, out)
        elif c["status"] == "human" or c["outcome"] == "opted_out":
            pass  # operator owns the chat, or the customer asked us to stop
        else:
            await self.turn(c, text, u, out)
        for t in out:
            self.send(c, t)
        self.db.save(c)
        return out

    async def opt_out(self, c, out):
        hashed = hashlib.sha256(self.contact(c).encode()).hexdigest()
        self.db.run("INSERT OR IGNORE INTO optouts VALUES(?,?)", (c["tenant"], hashed))
        if c["outcome"] != "opted_out":
            await self.write(c, "opt-out", {})
            out.append(reply("opted_out", c["language"]))
        c["status"], c["outcome"], c["data"]["pending"] = "closed", "opted_out", None
        self.db.event(c["tenant"], c["awb"], "opted_out")

    def flag(self, c, what):
        if what not in c["data"]["flags"]:
            c["data"]["flags"].append(what)
        self.db.event(c["tenant"], c["awb"], "flagged", what)

    async def turn(self, c, text, u, out):
        d, lang = c["data"], c["language"]
        allowed = brand_config(c["brand"])["allowed_actions"]
        pending = d.get("pending")
        say = lambda key, **kw: out.append(reply(key, lang, **kw))
        has_slot = bool(u["date"] or u["slot"])

        if u["money"]:
            say("no_money")
            self.flag(c, "asked_refund_or_discount")
        if u["abuse"]:
            self.flag(c, "abusive")
            if not (has_slot or u["intent"] == "cancel" or u["looks_like_address"]):
                say("abuse_close")
                c["status"], c["outcome"], d["pending"] = "closed", c["outcome"] or "closed_abuse", None
                return
        if u["offtopic"] and not u["money"]:
            say("off_topic")
            if pending:
                say(CONFIRM_KEY[pending["type"]], **pending.get("show", {}))
            elif c["status"] != "closed":
                say("ask_address" if c["reason"] == "address" else "ask_slot")
            return
        if u["intent"] == "human":
            c["status"] = "human"
            self.flag(c, "asked_for_human")
            say("handoff")
            return

        # A confirmation is waiting.
        if pending and u["yes"] and not (u["intent"] in ("cancel", "prepaid") and pending["type"] != u["intent"].replace("cancel", "rto")):
            new_slot = has_slot and pending["type"] == "reattempt" and self.differs(d, pending, u)
            new_address = pending["type"] == "address" and u["pincode"] and u["pincode"] != pending["body"]["pincode"]
            if not (new_slot or new_address):
                await self.commit(c, pending, say)
                return
        if pending and u["no"] and not has_slot and not u["looks_like_address"] and u["intent"] not in ("prepaid",):
            kind = pending["type"]
            if kind == "rto" and u["intent"] in ("cancel", "not_ordered"):
                say("confirm_cancel")
                return
            d["pending"] = None
            if kind == "address":
                say("ask_address")
            else:
                d["slot"] = {}
                say("ask_slot")
            return

        intent = u["intent"]
        if intent in ("cancel", "not_ordered"):
            if "rto" not in allowed:
                say("not_allowed")
                self.flag(c, "cancel_requested")
                return
            why = "not_ordered" if intent == "not_ordered" or c["reason"] == "not_ordered" else "customer_refused"
            await self.propose(c, {"type": "rto", "body": {"reason": why}}, "confirm_cancel", say)
            return
        if intent == "prepaid":
            if "prepaid" not in allowed:
                say("not_allowed")
                return
            await self.propose(c, {"type": "prepaid", "body": {"mode": "prepaid"}}, "confirm_prepaid", say)
            return

        if "address" in allowed and (u["looks_like_address"] or (u["landmark"] and c["reason"] == "address") or d.get("partial_address")):
            if await self.address_step(c, u, say):
                if has_slot:
                    d["slot"] = {"date": u["date"].isoformat() if u["date"] else None, "slot": u["slot"]}
                return

        if has_slot or (u["yes"] and d["slot"]):
            await self.slot_step(c, u, say)
            return

        if u["no"] and c["reason"] in ("refused", "not_ordered") and not pending:
            why = "not_ordered" if c["reason"] == "not_ordered" else "customer_refused"
            await self.propose(c, {"type": "rto", "body": {"reason": why}}, "confirm_cancel", say)
        elif u["money"]:
            return
        elif c["status"] == "closed":
            say("closed")
        elif pending:
            say(CONFIRM_KEY[pending["type"]], **pending.get("show", {}))
        elif c["reason"] == "address" and "address_updated" not in d.get("done", []):
            say("ask_address")
        else:
            if not u["yes"]:
                say("off_topic")
            say("ask_slot")

    def differs(self, d, pending, u):
        body = pending["body"]
        return bool((u["date"] and u["date"].isoformat() != body["date"]) or (u["slot"] and u["slot"] != body["slot"]))

    async def propose(self, c, pending, key, say, **show):
        c["status"] = "awaiting" if c["status"] in OPEN + ("closed",) else c["status"]
        pending["show"] = show
        c["data"]["pending"] = pending
        if pending["type"] != "address":
            c["data"].pop("partial_address", None)
        if brand_config(c["brand"])["confirm_before_write"]:
            say(key, **show)
        else:
            await self.commit(c, pending, say)

    async def slot_step(self, c, u, say):
        d, lang = c["data"], c["language"]
        prev = d.get("slot") or {}
        day = u["date"] or (date.fromisoformat(prev["date"]) if prev.get("date") else None)
        slot = u["slot"] or prev.get("slot")
        d["slot"] = {"date": day.isoformat() if day else None, "slot": slot}
        if not day:
            say("ask_slot")
            return
        if nlu.slot_problem(day, slot):
            d["slot"], d["pending"] = {}, None
            say("bad_date", options=self.options(lang))
            return
        if not slot:
            say("ask_time", date=day.strftime("%a %d %b"))
            return
        pending = {"type": "reattempt", "body": {"date": day.isoformat(), "slot": slot, "note": "Confirmed by customer on chat"}}
        await self.propose(c, pending, "confirm_slot", say, date=day.strftime("%a %d %b"), slot=SLOT_NAMES[lang][slot])

    def options(self, lang):
        now = nlu.now_ist()
        days = [now.date() + timedelta(days=i) for i in range(4)]
        ok = [x for x in days if not nlu.slot_problem(x, "evening", now)]
        return ", ".join(x.strftime("%a %d %b") for x in ok)

    async def address_step(self, c, u, say):
        d = c["data"]
        old, part = d.get("address") or {}, d.get("partial_address") or {}
        line1 = u["line1"] or part.get("line1", "")
        pin = u["pincode"] or part.get("pincode", "")
        landmark = u["landmark"] or part.get("landmark", "")
        if u["bad_pincode"]:
            d["partial_address"] = {"line1": line1, "landmark": landmark}
            say("bad_pincode")
            return True
        if not (line1 or pin or landmark):
            return False
        if not line1 and not pin:  # landmark only: keep the address on file
            line1, pin = old.get("line1", ""), str(old.get("pincode", ""))
        d["partial_address"] = {"line1": line1, "pincode": pin, "landmark": landmark}
        if not pin:
            say("ask_pincode")
            return True
        same_area = pin[:3] == str(old.get("pincode", ""))[:3]
        city = old.get("city", "") if same_area else PIN_CITIES.get(pin[:3], "")
        try:
            info = await self.client(c["api_key"]).pincode(pin)
            if not (info.get("valid", True) and info.get("serviceable", True)):
                d["partial_address"] = {"line1": line1, "landmark": landmark}
                say("unserviceable", pincode=pin)
                return True
            city = info.get("city") or city
        except TMSError:
            self.flag(c, "pincode_unverified")
        if not city:  # unknown area: keep the old city and ask ops to check it
            city = old.get("city", "")
            self.flag(c, "check_city")
        if not line1:
            line1 = old.get("line1", "") if pin == str(old.get("pincode")) else ""
        if not line1:
            say("ask_address")
            return True
        body = {"line1": line1, "landmark": landmark or old.get("landmark", ""), "city": city, "pincode": pin}
        shown = ", ".join(str(v) for v in body.values() if v)
        await self.propose(c, {"type": "address", "body": body}, "confirm_address", say, address=shown)
        return True

    async def commit(self, c, pending, say):
        d, kind, body = c["data"], pending["type"], pending["body"]
        if kind == "reattempt" and nlu.slot_problem(date.fromisoformat(body["date"]), body["slot"]):
            d["pending"], d["slot"] = None, {}
            say("bad_date", options=self.options(c["language"]))
            return
        action = {"reattempt": "reattempt", "address": "address", "rto": "rto", "prepaid": "payment-mode"}[kind]
        d["pending"] = None
        if not await self.write(c, action, body):
            rejected = self.db.one("SELECT status FROM writes WHERE tenant=? AND awb=? AND action=? ORDER BY ts DESC",
                                   (c["tenant"], c["awb"], action))["status"] == "failed"
            if rejected and kind == "address":
                c["status"] = "open"
                d.pop("partial_address", None)
                say("unserviceable", pincode=body["pincode"])
                return
            self.flag(c, "write_pending")
            c["status"] = "open"
            say("pending")
            return
        outcome = OUTCOMES[action]
        d.setdefault("done", []).append(outcome)
        show = pending.get("show", {})
        say({"reattempt": "done_slot", "address": "done_address", "rto": "done_cancel", "prepaid": "done_prepaid"}[kind], **show)
        if kind == "address":
            d.pop("partial_address", None)
            d["address"] = body
            c["outcome"] = outcome
            if "reattempt_scheduled" not in d["done"]:
                c["status"] = "open"
                if d.get("slot"):
                    await self.slot_step(c, {"date": None, "slot": None}, say)
                else:
                    say("ask_slot")
                return
        else:
            c["outcome"] = outcome
        d["slot"] = {}
        c["status"], c["resolved_at"] = "closed", time.time()

    # ---------- reminder ----------
    def send_reminders(self, after_seconds):
        """One reminder after silence; if still silent after the same wait, hand the case to ops."""
        sent = 0
        rows = self.db.run("SELECT id FROM conversations WHERE status IN ('open','awaiting') AND updated<?",
                           (time.time() - after_seconds,))
        for row in rows:
            c = self.db.conversation(row["id"])
            msgs = self.db.messages(c["id"])
            if not msgs or msgs[-1]["sender"] == "customer" or self.opted_out(c):
                continue
            if c["reminded"]:
                c["status"] = "human"
                self.flag(c, "no_reply")
            else:
                self.send(c, reply("reminder", c["language"], awb=c["awb"]))
                c["reminded"] = 1
                sent += 1
            self.db.save(c)
        return sent
