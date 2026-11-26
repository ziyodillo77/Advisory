#!/usr/bin/env python3
"""UBO Desk: local UBO and enhanced due-diligence screening.

Runs only on this computer (binds 127.0.0.1). Python 3.9+ standard library only.
Searches, cases and notes stay in ./data on this machine. The only outbound
traffic is the fixed public-source queries listed in ubo/live.py and the list
downloads in ubo/sync.py.

Usage:  python3 server.py [--port 8790] [--no-browser]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ubo import dossier, engine, index, store, sync, ubo_calc  # noqa: E402

DATA = Path(os.environ.get("UBO_DESK_DATA") or HERE / "data")
MAX_BODY = 2 << 20


def load_env(path: Path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$", line)
        if m and not line.lstrip().startswith("#") and m.group(2):
            os.environ.setdefault(m.group(1), m.group(2).strip().strip('"').strip("'"))


class App:
    def __init__(self):
        self.idx = index.connect(DATA / "index.sqlite")
        self.store = store.Store(DATA / "cases.sqlite", os.environ.get("UBO_DESK_ANALYST"))
        self.token = secrets.token_urlsafe(24)
        self.sync_log: list[str] = []
        self.sync_running = False

    def start_sync(self, peps: bool):
        if self.sync_running:
            return False
        self.sync_running, self.sync_log = True, []

        def run():
            try:
                cols = sync.DEFAULT_OS + (["peps"] if peps else [])
                done = sync.sync(DATA, cols, official=True, log=self.sync_log.append)
                self.store.audit("sync", {"datasets": index.dataset_status(self.idx), "completed": done})
                self.sync_log.append("DONE")
            except Exception as e:
                self.sync_log.append(f"FAILED: {e}")
            finally:
                self.sync_running = False

        threading.Thread(target=run, daemon=True).start()
        return True


APP: App | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "UBODesk/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("  " + fmt % args + "\n")

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        p = self.path.split("?")[0]
        a = APP
        if p == "/":
            html = (HERE / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", a.token)
            return self._send(200, html, "text/html; charset=utf-8",
                              {"Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"})
        if p == "/api/status":
            keys = {k: bool(os.environ.get(k)) for k in ("COMPANIES_HOUSE_API_KEY", "OPENCORPORATES_API_TOKEN",
                                                         "COURTLISTENER_TOKEN", "SEC_USER_AGENT")}
            return self._send(200, {"datasets": index.dataset_status(a.idx), "sync_running": a.sync_running,
                                    "keys": keys, "analyst": a.store.analyst, "audit": a.store.verify(),
                                    "jurisdictions_as_of": engine.load_juris().get("as_of")})
        if p == "/api/sync":
            return self._send(200, {"running": a.sync_running, "log": a.sync_log[-200:]})
        if p == "/api/cases":
            return self._send(200, a.store.cases())
        if p == "/api/audit":
            return self._send(200, {"verify": a.store.verify(), "rows": a.store.audit_log()})
        m = re.fullmatch(r"/api/case/(\d+)(/dossier\.(md|json))?", p)
        if m:
            c = a.store.case(int(m.group(1)))
            if not c:
                return self._send(404, {"error": "no such case"})
            if m.group(3) == "md":
                a.store.audit("export", {"case": c["id"], "format": "md"})
                return self._send(200, dossier.markdown(c), "text/markdown; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="dossier-{c["id"]}.md"'})
            if m.group(3) == "json":
                a.store.audit("export", {"case": c["id"], "format": "json"})
                return self._send(200, c, extra={"Content-Disposition": f'attachment; filename="dossier-{c["id"]}.json"'})
            return self._send(200, c)
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if self.headers.get("X-Token") != APP.token:
            return self._send(403, {"error": "missing or wrong token (reload the page)"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(415, {"error": "json only"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            return self._route(self.path, body)
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:  # report, don't crash the server
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def _route(self, p, b):
        a = APP
        if p == "/api/screen":
            q = _query(b)
            edges = b.get("edges") or None
            res = engine.screen(a.idx, q, use_live=bool(b.get("live", True)), ubo_edges=edges,
                                threshold=float(b.get("threshold") or 25))
            cid = a.store.save_case(q, res)
            return self._send(200, a.store.case(cid))
        if p == "/api/disposition":
            cid = int(b["case_id"])
            a.store.dispose(cid, str(b["hit_id"]), b.get("decision", ""), b.get("note", ""))
            c = a.store.case(cid)
            a.store.update_result(cid, engine.rerate(c["result"], c["dispositions"]))
            return self._send(200, a.store.case(cid))
        if p == "/api/ubo":
            edges, thr = b.get("edges") or [], float(b.get("threshold") or 25)
            cid = b.get("case_id")
            if cid:
                c = a.store.case(int(cid))
                res = ubo_calc.compute(edges, c["query"]["name"], thr)
                c["result"]["ubo"] = res
                a.store.update_result(c["id"], engine.rerate(c["result"], c["dispositions"]))
                a.store.audit("ubo", {"case": c["id"], "edges": edges, "threshold": thr,
                                      "ubos": [u["name"] for u in res["ubos"]]})
                return self._send(200, a.store.case(c["id"]))
            return self._send(200, {"ubo": ubo_calc.compute(edges, str(b.get("target", "")).strip(), thr)})
        if p == "/api/batch":
            names = [n.strip() for n in b.get("names", []) if n and n.strip()][:500]
            rows = []
            for name in names:
                q = _query({"name": name, "kind": b.get("kind", "")})
                res = engine.screen(a.idx, q, use_live=bool(b.get("live", False)))
                cid = a.store.save_case(q, res)
                top = max((h.get("score") or 0 for s in res["sources"] for h in s["hits"] if h.get("score") is not None), default=0)
                rows.append({"case_id": cid, "name": name, "verdict": res["risk"]["verdict"], "top_score": top,
                             "hits": sum(len(s["hits"]) for s in res["sources"])})
            return self._send(200, rows)
        if p == "/api/sync":
            ok = a.start_sync(bool(b.get("peps")))
            return self._send(200 if ok else 409, {"started": ok})
        return self._send(404, {"error": "not found"})


def _query(b):
    name = str(b.get("name", "")).strip()
    if not 2 <= len(name) <= 200:
        raise ValueError("name must be 2-200 characters")
    kind = b.get("kind") if b.get("kind") in ("person", "org") else ""
    country = str(b.get("country", "")).strip().upper()[:6]
    dob = str(b.get("dob", "")).strip()[:10]
    if dob and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", dob):
        raise ValueError("date of birth must be YYYY, YYYY-MM or YYYY-MM-DD")
    return {"name": name, "kind": kind, "country": country, "dob": dob}


def main():
    global APP
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    load_env(HERE / ".env")
    APP = App()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"UBO Desk running at {url}  (Ctrl+C to stop)\nData folder: {DATA}")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
