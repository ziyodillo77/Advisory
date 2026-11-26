"""Rule-based, explainable risk rating.

Each pillar lists the hits behind it, and each hit cites its source, link,
retrieval time and match explanation. A hit marked 'false_positive' by an
analyst drops out; 'confirmed' turns a potential flag into a confirmed one.
If a core source failed, the result says INCOMPLETE: no hits from a source
that was not read is not a clearance.
"""

from __future__ import annotations

import hashlib

SEVERITY = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

PILLARS = {
    "sanctions": ("Sanctions / watchlist", "critical"),
    "crime": ("Law enforcement / wanted", "high"),
    "pep": ("PEP / public office", "high"),
    "debarment": ("Procurement debarment", "high"),
    "offshore": ("Offshore leaks / secrecy links", "medium"),
    "media": ("Adverse media", "medium"),
    "litigation": ("Litigation", "medium"),
    "jurisdiction": ("Jurisdiction risk", "medium"),
    "opacity": ("Corporate opacity / UBO", "medium"),
}
MIN_SCORE = {"sanctions": 85, "crime": 85, "pep": 88, "debarment": 85, "offshore": 85}
CORE_SOURCES = {"Local lists", "ICIJ Offshore Leaks"}


def rate(sources: list[dict], dispositions: dict, juris: dict, country: str = "", ubo: dict | None = None) -> dict:
    pillars = {k: {"label": v[0], "severity_if_hit": v[1], "status": "clear", "hits": []} for k, v in PILLARS.items()}
    for src in sources:
        for h in src.get("hits", []):
            p = h.get("pillar")
            if p not in pillars:
                continue
            d = dispositions.get(h["id"], {}).get("decision")
            if d == "false_positive":
                continue
            if h.get("score") is not None and h["score"] < MIN_SCORE.get(p, 0) and d != "confirmed":
                continue
            if p == "media" and "full name in headline" not in h.get("why", []):
                continue  # name only in body text: listed under other results, not rated
            pillars[p]["hits"].append({**h, "source": src["source"], "retrieved_at": src["retrieved_at"], "decision": d})

    cc = (country or "").upper().strip()
    if cc:
        for key, sev, label in (("fatf_call_for_action", "high", "FATF call for action"),
                                ("fatf_increased_monitoring", "medium", "FATF increased monitoring"),
                                ("offshore_layering", "medium", "Offshore layering jurisdiction (policy list)")):
            if cc in juris.get(key, {}):
                pillars["jurisdiction"]["hits"].append({
                    "id": f"juris:{key}:{cc}", "title": f"{juris[key][cc]}: {label}", "source": "config/jurisdictions.json",
                    "retrieved_at": juris.get("as_of", ""), "url": "https://www.fatf-gafi.org/en/countries/black-and-grey-lists.html",
                    "why": [f"country code {cc}", f"list as of {juris.get('as_of', '?')}"], "decision": "confirmed", "sev": sev})
    if ubo:
        for f in ubo.get("flags", []):
            pillars["opacity"]["hits"].append({"id": "ubo:" + hashlib.sha1(f.encode()).hexdigest()[:10], "title": f, "source": "UBO calculator",
                                               "retrieved_at": "", "url": "", "why": ["from the ownership data entered"],
                                               "decision": "confirmed"})

    overall = "low"
    for k, p in pillars.items():
        if not p["hits"]:
            continue
        sev = p["severity_if_hit"]
        if k == "jurisdiction":
            sev = max((h.get("sev", "medium") for h in p["hits"]), key=lambda s: SEVERITY[s])
        confirmed = any(h.get("decision") == "confirmed" for h in p["hits"])
        p["status"] = "confirmed" if confirmed else "potential - needs analyst review"
        p["severity"] = sev
        if SEVERITY[sev] > SEVERITY[overall]:
            overall = sev

    failed = [s["source"] for s in sources if s["status"] in ("failed", "blocked")]
    skipped = [s["source"] for s in sources if s["status"] == "skipped"]
    core_failed = [s for s in failed if s in CORE_SOURCES]
    # Identity matches need a decision each; news articles are read as a group.
    pending = sum(1 for p in pillars.values() for h in p["hits"] if not h.get("decision") and h.get("score") is not None)
    if core_failed:
        verdict = f"INCOMPLETE: core source(s) not read ({', '.join(core_failed)}). This is not a clearance."
    elif pending:
        verdict = f"{overall.upper()} (provisional): {pending} potential hit(s) await analyst review."
    else:
        verdict = f"{overall.upper()}"
    if not core_failed and not any(s["source"] == "ICIJ Offshore Leaks" for s in sources):
        verdict += " (local lists only: live sources not queried)"
    return {"overall": overall, "verdict": verdict, "pillars": pillars, "failed_sources": failed,
            "skipped_sources": skipped, "pending_reviews": pending}
