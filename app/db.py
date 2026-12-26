import json, sqlite3, threading, time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(
  id TEXT PRIMARY KEY, tenant TEXT, api_key TEXT, awb TEXT, status TEXT, outcome TEXT, reason TEXT,
  language TEXT, brand TEXT, data TEXT, created REAL, updated REAL, resolved_at REAL,
  reminded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, cid TEXT, sender TEXT, text TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS timeline(id INTEGER PRIMARY KEY, tenant TEXT, awb TEXT, type TEXT, detail TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS writes(key TEXT PRIMARY KEY, cid TEXT, tenant TEXT, awb TEXT, action TEXT,
  body TEXT, status TEXT, attempts INTEGER DEFAULT 0, ts REAL);
CREATE TABLE IF NOT EXISTS optouts(tenant TEXT, contact TEXT, PRIMARY KEY(tenant, contact));
"""


class DB:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.conn.executescript(SCHEMA)

    def run(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            rows = [dict(r) for r in cur.fetchall()]
            self.conn.commit()
            return rows

    def one(self, sql, args=()):
        rows = self.run(sql, args)
        return rows[0] if rows else None

    def conversation(self, cid):
        row = self.one("SELECT * FROM conversations WHERE id=?", (cid,))
        if row:
            row["data"] = json.loads(row["data"] or "{}")
        return row

    def save(self, c):
        c["updated"] = time.time()
        cols = ["id", "tenant", "api_key", "awb", "status", "outcome", "reason", "language", "brand",
                "data", "created", "updated", "resolved_at", "reminded"]
        vals = [json.dumps(c["data"], ensure_ascii=False) if k == "data" else c.get(k) for k in cols]
        self.run(f"INSERT OR REPLACE INTO conversations({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)

    def add_message(self, cid, sender, text):
        self.run("INSERT INTO messages(cid,sender,text,ts) VALUES(?,?,?,?)", (cid, sender, text, time.time()))

    def messages(self, cid):
        return self.run("SELECT sender,text,ts FROM messages WHERE cid=? ORDER BY id", (cid,))

    def event(self, tenant, awb, type_, detail=""):
        self.run("INSERT INTO timeline(tenant,awb,type,detail,ts) VALUES(?,?,?,?,?)",
                 (tenant, awb, type_, detail, time.time()))

    def timeline(self, tenant, awb):
        return self.run("SELECT type,detail,ts FROM timeline WHERE tenant=? AND awb=? ORDER BY id", (tenant, awb))
