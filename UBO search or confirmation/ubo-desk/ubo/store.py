"""Cases, analyst decisions and a hash-chained audit trail (SQLite).

Each audit row stores sha256(previous hash + row content). Editing or deleting
any past row breaks every hash after it, and verify() reports where.
"""

from __future__ import annotations

import datetime as dt
import getpass
import hashlib
import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY, created TEXT, analyst TEXT, subject TEXT, kind TEXT,
  query TEXT, result TEXT, result_sha256 TEXT
);
CREATE TABLE IF NOT EXISTS dispositions (
  case_id INTEGER, hit_id TEXT, decision TEXT, note TEXT, analyst TEXT, ts TEXT,
  PRIMARY KEY (case_id, hit_id)
);
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY, ts TEXT, analyst TEXT, action TEXT, detail TEXT, prev TEXT, hash TEXT
);
"""
DECISIONS = {"confirmed", "false_positive", "escalate"}


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _h(prev, ts, analyst, action, detail):
    return hashlib.sha256("\x1f".join([prev, ts, analyst, action, detail]).encode()).hexdigest()


class Store:
    def __init__(self, path: Path, analyst: str | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.analyst = analyst or getpass.getuser()

    def audit(self, action: str, detail: dict):
        with self.lock:
            row = self.con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev = row[0] if row else "genesis"
            ts, d = _now(), json.dumps(detail, ensure_ascii=False, sort_keys=True)
            self.con.execute("INSERT INTO audit (ts, analyst, action, detail, prev, hash) VALUES (?,?,?,?,?,?)",
                             (ts, self.analyst, action, d, prev, _h(prev, ts, self.analyst, action, d)))
            self.con.commit()

    def verify(self) -> dict:
        prev, n = "genesis", 0
        for seq, ts, an, ac, de, pv, hs in self.con.execute("SELECT * FROM audit ORDER BY seq"):
            if pv != prev or _h(pv, ts, an, ac, de) != hs:
                return {"ok": False, "broken_at": seq, "checked": n}
            prev, n = hs, n + 1
        return {"ok": True, "checked": n}

    def save_case(self, query: dict, result: dict) -> int:
        blob = json.dumps(result, ensure_ascii=False, sort_keys=True)
        sha = hashlib.sha256(blob.encode()).hexdigest()
        with self.lock:
            cur = self.con.execute(
                "INSERT INTO cases (created, analyst, subject, kind, query, result, result_sha256) VALUES (?,?,?,?,?,?,?)",
                (_now(), self.analyst, query["name"], query.get("kind", ""), json.dumps(query, ensure_ascii=False), blob, sha))
            self.con.commit()
            cid = cur.lastrowid
        self.audit("search", {"case": cid, "query": query, "result_sha256": sha,
                              "sources": {s["source"]: s["status"] for s in result.get("sources", [])},
                              "datasets": result.get("datasets", [])})
        return cid

    def update_result(self, cid: int, result: dict):
        blob = json.dumps(result, ensure_ascii=False, sort_keys=True)
        with self.lock:
            self.con.execute("UPDATE cases SET result=?, result_sha256=? WHERE id=?",
                             (blob, hashlib.sha256(blob.encode()).hexdigest(), cid))
            self.con.commit()

    def case(self, cid: int) -> dict | None:
        r = self.con.execute("SELECT id, created, analyst, subject, kind, query, result, result_sha256 FROM cases WHERE id=?", (cid,)).fetchone()
        if not r:
            return None
        return {"id": r[0], "created": r[1], "analyst": r[2], "subject": r[3], "kind": r[4],
                "query": json.loads(r[5]), "result": json.loads(r[6]), "result_sha256": r[7],
                "dispositions": self.dispositions(cid)}

    def cases(self, limit=200) -> list[dict]:
        rows = self.con.execute("SELECT id, created, analyst, subject, kind, json_extract(result, '$.risk.verdict') FROM cases ORDER BY id DESC LIMIT ?", (limit,))
        return [{"id": a, "created": b, "analyst": c, "subject": d, "kind": e, "verdict": f} for a, b, c, d, e, f in rows]

    def dispositions(self, cid: int) -> dict:
        return {h: {"decision": d, "note": n, "analyst": a, "ts": t}
                for h, d, n, a, t in self.con.execute("SELECT hit_id, decision, note, analyst, ts FROM dispositions WHERE case_id=?", (cid,))}

    def dispose(self, cid: int, hit_id: str, decision: str, note: str):
        if decision not in DECISIONS:
            raise ValueError("decision must be confirmed, false_positive or escalate")
        if len((note or "").strip()) < 10:
            raise ValueError("a justification note of at least 10 characters is required")
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO dispositions VALUES (?,?,?,?,?,?)",
                             (cid, hit_id, decision, note.strip(), self.analyst, _now()))
            self.con.commit()
        self.audit("disposition", {"case": cid, "hit": hit_id, "decision": decision, "note": note.strip()})

    def audit_log(self, limit=500) -> list[dict]:
        cols = ["seq", "ts", "analyst", "action", "detail", "prev", "hash"]
        return [dict(zip(cols, r)) for r in self.con.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (limit,))]
