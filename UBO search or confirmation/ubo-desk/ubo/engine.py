"""One screening run: local lists + live sources + UBO maths + risk rating."""

from __future__ import annotations

import json
from pathlib import Path

from . import index, live, risk, ubo_calc

PILLAR_OF_COLLECTION = {"sanctions": "sanctions", "crime": "crime", "peps": "pep", "debarment": "debarment"}
HERE = Path(__file__).resolve().parent.parent


def load_juris() -> dict:
    return json.loads((HERE / "config" / "jurisdictions.json").read_text(encoding="utf-8"))


def local_lists(con, q) -> dict:
    ds = index.dataset_status(con)
    if not ds:
        return live._result("Local lists", "local index", status="failed",
                            note="No lists downloaded yet. Open the Data tab and run Sync (or: python3 scripts/sync_datasets.py).")
    hits = []
    for r in index.search(con, q, min_score=75):
        dob = f" | DOB {r['dob']}" if r["dob"] else ""
        cc = f" | {r['countries']}" if r["countries"] else ""
        hits.append({"id": f"list:{r['source']}:{r['ext_id']}", "title": r["caption"], "url": r["url"],
                     "subtitle": f"{r['source']} [{r['kind']}]{dob}{cc} | {r['details'][:400]}",
                     "score": r["score"], "why": r["why"], "pillar": PILLAR_OF_COLLECTION.get(r["collection"], "sanctions")})
    names = ", ".join(f"{d['name']} ({d['rows']}, {d['fetched_at'][:10]})" for d in ds)
    return live._result("Local lists", "local index", hits, note=f"Searched: {names}", extra={"datasets": ds})


def screen(con, q: dict, use_live=True, ubo_edges=None, threshold=25.0, dispositions=None) -> dict:
    q = {k: (v.strip() if isinstance(v, str) else v) for k, v in q.items()}
    sources = [local_lists(con, q)]
    if use_live:
        sources += live.run_all(q)
    suggested = [e for s in sources for e in s.get("ubo_edges", [])]
    ubo = None
    if ubo_edges:
        ubo = ubo_calc.compute(ubo_edges, q["name"], threshold)
    juris = load_juris()
    return {
        "query": q, "sources": sources, "suggested_edges": suggested, "ubo": ubo,
        "risk": risk.rate(sources, dispositions or {}, juris, q.get("country", ""), ubo),
        "datasets": sources[0].get("datasets", []), "jurisdictions_as_of": juris.get("as_of"),
        "manual_checks": live.manual_links(q),
    }


def rerate(result: dict, dispositions: dict) -> dict:
    juris = load_juris()
    result["risk"] = risk.rate(result["sources"], dispositions, juris, result["query"].get("country", ""), result.get("ubo"))
    return result
