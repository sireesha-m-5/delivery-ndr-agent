import asyncio, hmac, logging, re, time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from .agent import Agent
from .config import Settings
from .db import DB
from .pii import mask_phone, setup_logging
from .tms import TMSError, tenant_of

log = logging.getLogger("app")
STATIC = Path(__file__).parent / "static"


class Start(BaseModel):
    awb: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    tms_api_key: str | None = None


class ConsoleStart(BaseModel):
    awb: str = ""


class Msg(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


def create_app(settings=None, client_factory=None):
    settings = settings or Settings()
    db = DB(settings.db_path)
    agent = Agent(db, settings, client_factory)
    locks: dict[str, asyncio.Lock] = {}

    async def ingest(ndr):
        """Start a conversation once per NDR event."""
        key, awb = settings.tms_key, str(ndr.get("awb", ""))
        if not (key and awb):
            return False
        async with locks.setdefault("ingest:" + awb, asyncio.Lock()):
            if db.one("SELECT 1 x FROM conversations WHERE tenant=? AND awb=?", (tenant_of(key), awb)):
                return False
            await agent.start(awb, key, ndr=ndr)
            return True

    job = {"state": "idle", "found": 0, "started": 0, "skipped": 0, "failed": 0, "message": ""}
    tasks = set()

    def describe(e):
        if e.status in (401, 403):
            return "The TMS rejected the API key. Check TMS_API_KEY in your host settings."
        if e.status == 429:
            return "The TMS rate limit (30 requests a minute) was hit. Wait a minute and try again."
        if e.status is None or e.status >= 500:
            return f"The TMS did not respond after several retries ({e.status or 'network error'}). Try again."
        return f"The TMS rejected the request (HTTP {e.status})."

    async def pull():
        async for ndr in agent.client(settings.tms_key).ndr_pages():
            job["found"] += 1
            try:
                job["started" if await ingest(ndr) else "skipped"] += 1
            except Exception as e:  # one bad record must not stop the rest
                job["failed"] += 1
                log.error("could not start a chat: %s: %s", type(e).__name__, e)
            if job["started"] >= settings.start_batch:
                break

    async def run_pull():
        try:
            await asyncio.wait_for(pull(), 180)
            job["state"] = "done"
            if not job["found"]:
                job["message"] = "The TMS returned no open NDR records."
            else:
                job["message"] = (f"Read {job['found']} open NDRs: started {job['started']} new chats, "
                                  f"{job['skipped']} already had one, {job['failed']} failed.")
        except TMSError as e:
            job["state"], job["message"] = "error", describe(e)
        except asyncio.TimeoutError:
            job["state"], job["message"] = "error", f"Timed out after 3 minutes; {job['started']} chats started."
        except Exception as e:
            log.error("pull failed: %s: %s", type(e).__name__, e)
            job["state"], job["message"] = "error", f"Unexpected error ({type(e).__name__}). See the server log."

    def start_pull():
        """One pull at a time, in the background, so no browser request has to wait for it."""
        if job["state"] != "running":
            job.update(state="running", found=0, started=0, skipped=0, failed=0, message="")
            task = asyncio.create_task(run_pull())
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def worker():
        last_poll = 0
        while True:
            try:
                await agent.retry_pending()
                agent.send_reminders(settings.reminder_minutes * 60)
                if settings.poll_seconds and settings.tms_key and time.time() - last_poll >= settings.poll_seconds:
                    last_poll = time.time()
                    start_pull()
            except Exception as e:
                log.error("worker error: %s: %s", type(e).__name__, e)
            await asyncio.sleep(15)

    @asynccontextmanager
    async def lifespan(app):
        if settings.console_token_generated:
            print(f"CONSOLE_TOKEN not set. Temporary console token: {settings.console_token}", flush=True)
        task = asyncio.create_task(worker())
        yield
        task.cancel()

    setup_logging()
    app = FastAPI(title="Dellivery NDR agent", lifespan=lifespan)
    app.state.agent, app.state.db = agent, db

    async def turn(cid, text):
        if not db.conversation(cid):
            raise HTTPException(404, "unknown conversation")
        async with locks.setdefault(cid, asyncio.Lock()):
            return await agent.handle(cid, text)

    async def start(awb, key):
        try:
            return await agent.start(awb, key)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except TMSError as e:
            raise HTTPException(401 if e.status == 401 else 502, "TMS request failed")

    def auth(x_console_token: str = Header("")):
        if not hmac.compare_digest(x_console_token.encode(), settings.console_token.encode()):
            raise HTTPException(401, "bad console token")

    def wrap(texts):
        return [{"text": t} for t in texts]

    # ---------- eval hooks ----------
    if settings.eval_hooks:
        @app.post("/api/eval/conversations")
        async def eval_start(body: Start):
            # Never fall back to the server's own key: this route has no login.
            if not body.tms_api_key:
                raise HTTPException(400, "tms_api_key required")
            c, out = await start(body.awb, body.tms_api_key)
            return {"conversation_id": c["id"], "messages": wrap(out)}

        @app.post("/api/eval/conversations/{cid}/messages")
        async def eval_message(cid: str, body: Msg):
            return {"messages": wrap(await turn(cid, body.text))}

    # ---------- customer chat (the unguessable conversation id is the credential) ----------
    @app.get("/chat/{cid}")
    def chat_page(cid: str):
        return FileResponse(STATIC / "chat.html")

    @app.get("/api/chat/{cid}")
    def chat_messages(cid: str):
        if not db.conversation(cid):
            raise HTTPException(404, "unknown conversation")
        return {"messages": db.messages(cid)}

    @app.post("/api/chat/{cid}/messages")
    async def chat_send(cid: str, body: Msg):
        return {"messages": wrap(await turn(cid, body.text))}

    # ---------- TMS webhook ----------
    @app.post("/api/webhooks/tms/{secret}")
    async def webhook(secret: str, request: Request, tasks: BackgroundTasks):
        if not settings.webhook_secret or not hmac.compare_digest(secret.encode(), settings.webhook_secret.encode()):
            raise HTTPException(404)
        payload = await request.json()
        ndr = payload.get("data") or payload.get("ndr") or payload
        tasks.add_task(ingest, ndr)
        return {"ok": True}

    # ---------- console ----------
    @app.get("/")
    def root():
        return RedirectResponse("/demo" if settings.public_demo else "/console")

    if settings.public_demo:
        @app.get("/demo")
        def demo_page():
            return FileResponse(STATIC / "demo.html")

        @app.get("/api/demo/conversations")
        def demo_list():
            # Only the server's own sandbox chats (never those of a test caller's key), and no names or phones.
            rows = db.run("""SELECT id, awb, reason, language, status, outcome FROM conversations
                             WHERE tenant=? ORDER BY status!='open', awb LIMIT 100""",
                          (tenant_of(settings.tms_key),))
            return [{**{k: r[k] for k in ("awb", "reason", "language", "status", "outcome")},
                     "chat_path": f"/chat/{r['id']}"} for r in rows]

    @app.get("/console")
    def console_page():
        return FileResponse(STATIC / "console.html")

    def summary(c):
        d = c["data"]
        return {"id": c["id"], "awb": c["awb"], "status": c["status"], "outcome": c["outcome"],
                "reason": c["reason"], "language": c["language"], "brand": c["brand"],
                "flags": d.get("flags", []), "phone": mask_phone(d.get("phone")),
                "created": c["created"], "updated": c["updated"]}

    @app.get("/api/console/conversations", dependencies=[Depends(auth)])
    def listing(status: str = "", outcome: str = "", reason: str = "", language: str = "", q: str = ""):
        rows = [summary(db.conversation(r["id"])) for r in db.run("SELECT id FROM conversations ORDER BY updated DESC LIMIT 500")]
        want = {"status": status, "outcome": outcome, "reason": reason, "language": language}
        return [r for r in rows if all(not v or r[k] == v for k, v in want.items()) and q.lower() in r["awb"].lower()]

    @app.get("/api/console/metrics", dependencies=[Depends(auth)])
    def metrics():
        rows = db.run("""SELECT c.*, EXISTS(SELECT 1 FROM messages m WHERE m.cid=c.id AND m.sender='agent') contacted,
                         EXISTS(SELECT 1 FROM messages m WHERE m.cid=c.id AND m.sender='customer') replied FROM conversations c""")
        contacted = [r for r in rows if r["contacted"]]
        resolved = [r for r in contacted if r["resolved_at"]]
        rescued = [r for r in contacted if r["outcome"] in ("reattempt_scheduled", "address_updated", "prepaid")]
        times = [r["resolved_at"] - r["created"] for r in resolved]
        return {"contacted": len(contacted), "replied": sum(bool(r["replied"]) for r in contacted),
                "resolved": len(resolved), "rescued": len(rescued),
                "rescued_pct": round(100 * len(rescued) / len(contacted), 1) if contacted else 0,
                "rto_confirmed": sum(r["outcome"] == "rto_confirmed" for r in rows),
                "avg_minutes_to_resolve": round(sum(times) / len(times) / 60, 1) if times else None,
                "pending_writes": db.one("SELECT COUNT(*) n FROM writes WHERE status='pending'")["n"]}

    def get(cid):
        c = db.conversation(cid)
        if not c:
            raise HTTPException(404, "unknown conversation")
        return c

    @app.get("/api/console/conversations/{cid}", dependencies=[Depends(auth)])
    def detail(cid: str):
        c = get(cid)
        return {**summary(c), "messages": db.messages(cid), "timeline": db.timeline(c["tenant"], c["awb"])}

    @app.post("/api/console/conversations/{cid}/takeover", dependencies=[Depends(auth)])
    def takeover(cid: str, release: bool = False):
        c = get(cid)
        if c["outcome"] == "opted_out":
            raise HTTPException(409, "customer opted out")
        c["status"] = "open" if release else "human"
        db.event(c["tenant"], c["awb"], "released_to_agent" if release else "human_takeover")
        db.save(c)
        return summary(c)

    @app.post("/api/console/conversations/{cid}/messages", dependencies=[Depends(auth)])
    def operator_send(cid: str, body: Msg):
        c = get(cid)
        if c["status"] != "human" or agent.opted_out(c):
            raise HTTPException(409, "take over first; opted-out customers cannot be messaged")
        agent.send(c, body.text, sender="operator")
        db.save(c)
        return {"ok": True}

    @app.post("/api/console/start", dependencies=[Depends(auth)])
    async def console_start(body: ConsoleStart):
        awb, key = body.awb.strip(), settings.tms_key
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", awb):
            raise HTTPException(400, "Enter a valid AWB (letters and numbers only).")
        if not key:
            raise HTTPException(400, "TMS_API_KEY is not set in your host settings.")
        async def find_or_start():
            async with locks.setdefault("ingest:" + awb, asyncio.Lock()):
                row = db.one("SELECT id FROM conversations WHERE tenant=? AND awb=? ORDER BY created DESC",
                             (tenant_of(key), awb))
                return bool(row), db.conversation(row["id"]) if row else (await agent.start(awb, key))[0]
        try:
            existing, c = await asyncio.wait_for(find_or_start(), 60)
        except LookupError:
            raise HTTPException(404, f"No NDR for {awb} under this TMS key. Each key has its own AWB numbers.")
        except TMSError as e:
            if e.status == 404:
                raise HTTPException(404, f"The TMS does not know AWB {awb} under this key.")
            raise HTTPException(502, describe(e))
        except asyncio.TimeoutError:
            raise HTTPException(504, "The TMS is slow or the rate limit is full. Try again in a minute.")
        return {**summary(c), "existing": existing, "chat_path": f"/chat/{c['id']}"}

    @app.post("/api/console/poll", dependencies=[Depends(auth)])
    async def console_poll():
        if not settings.tms_key:
            raise HTTPException(400, "TMS_API_KEY is not set in your host settings.")
        start_pull()
        return job

    @app.get("/api/console/poll", dependencies=[Depends(auth)])
    def console_poll_status():
        return job

    return app


app = create_app()
