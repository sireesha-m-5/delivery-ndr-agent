import asyncio, hmac, logging, time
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

    async def poll_once():
        started = 0
        async for ndr in agent.client(settings.tms_key).ndr_pages():
            if await ingest(ndr):
                started += 1
            if started >= settings.start_batch:
                break
        return started

    async def worker():
        last_poll = 0
        while True:
            try:
                await agent.retry_pending()
                agent.send_reminders(settings.reminder_minutes * 60)
                if settings.poll_seconds and settings.tms_key and time.time() - last_poll >= settings.poll_seconds:
                    last_poll = time.time()
                    await poll_once()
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
            key = body.tms_api_key or settings.tms_key
            if not key:
                raise HTTPException(400, "tms_api_key required")
            c, out = await start(body.awb, key)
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
        return RedirectResponse("/console")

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
    async def console_start(body: Start):
        key = body.tms_api_key or settings.tms_key
        if not key:
            raise HTTPException(400, "set TMS_API_KEY")
        c, _ = await start(body.awb, key)
        return summary(c)

    @app.post("/api/console/poll", dependencies=[Depends(auth)])
    async def console_poll():
        if not settings.tms_key:
            raise HTTPException(400, "set TMS_API_KEY")
        try:
            return {"started": await poll_once()}
        except TMSError:
            raise HTTPException(502, "TMS request failed")

    return app


app = create_app()
