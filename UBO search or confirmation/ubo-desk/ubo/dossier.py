"""Due-diligence dossier export (Markdown). JSON export is the raw case."""

from __future__ import annotations


def _esc(s) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def markdown(case: dict) -> str:
    r, q, disp = case["result"], case["query"], case["dispositions"]
    rk = r["risk"]
    L = [f"# Due diligence dossier: {q['name']}", "",
         f"- Case #{case['id']} | created {case['created']} | analyst {case['analyst']}",
         f"- Subject type: {q.get('kind') or 'not specified'} | country: {q.get('country') or '-'} | DOB: {q.get('dob') or '-'}",
         f"- Result hash (sha256): `{case['result_sha256']}`", "",
         f"## Verdict: {rk['verdict']}", "",
         "Scope: open sources and official public lists only. Absence of a hit means no match was found in the sources "
         "listed below as read; it is not proof that no risk exists.", "",
         "## Source coverage", "", "| Source | Status | Retrieved (UTC) | Hits | Note |", "|---|---|---|---|---|"]
    for s in r["sources"]:
        L.append(f"| {_esc(s['source'])} | {s['status']} | {s['retrieved_at']} | {len(s['hits'])} | {_esc(s['note'])} |")
    if r.get("datasets"):
        L += ["", "Local list versions:", ""]
        L += [f"- {d['name']}: {d['rows']} records, fetched {d['fetched_at']}, published {d['published_at'] or '-'}, "
              f"checksum {d['checksum']} ({'verified' if d['checksum_verified'] else 'recorded'}), licence: {d['licence']}"
              for d in r["datasets"]]
    L += ["", f"Jurisdiction lists as of: {r.get('jurisdictions_as_of')}", "", "## Risk pillars", ""]
    order = ["sanctions", "crime", "pep", "debarment", "offshore", "media", "litigation", "jurisdiction", "opacity"]
    for k, p in sorted(rk["pillars"].items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99):
        if not p["hits"]:
            L.append(f"### {p['label']}: no qualifying hits")
            continue
        L.append(f"### {p['label']}: {p.get('severity', '').upper()} ({p['status']})")
        for h in p["hits"]:
            d = disp.get(h["id"])
            L.append(f"- **{_esc(h['title'])}**" + (f" (match {h['score']}%)" if h.get("score") is not None else ""))
            L.append(f"  - Source: {h['source']}, retrieved {h.get('retrieved_at', '')}, {h.get('url') or ''}")
            if h.get("subtitle"):
                L.append(f"  - Record: {_esc(h['subtitle'])[:500]}")
            L.append(f"  - Why matched: {_esc('; '.join(h.get('why', [])))}")
            L.append(f"  - Analyst decision: " + (f"{d['decision']} by {d['analyst']} at {d['ts']}: {_esc(d['note'])}" if d else "PENDING"))
        L.append("")
    if disp:
        titles = {h["id"]: h.get("title", "") for s in r["sources"] for h in s["hits"]}
        L += ["## Analyst decisions (all, including rejected hits)", "", "| Hit | Record | Decision | By / when | Reason |", "|---|---|---|---|---|"]
        L += [f"| `{_esc(h)}` | {_esc(titles.get(h, ''))} | {d['decision']} | {d['analyst']} {d['ts']} | {_esc(d['note'])} |"
              for h, d in disp.items()]
        L.append("")
    if r.get("ubo"):
        u = r["ubo"]
        L += ["## Beneficial ownership", "", f"Threshold: {u['threshold']}%", "",
              "| Owner | Person? | Effective % | Control chain | UBO | Notes |", "|---|---|---|---|---|---|"]
        for o in u["owners"]:
            L.append(f"| {_esc(o['name'])} | {'yes' if o['is_natural_person'] else 'no'} | {o['effective_pct']:g} | "
                     f"{'yes' if o['control'] else 'no'} | {'**YES**' if o['ubo'] else 'no'} | {_esc('; '.join(o['notes']))} |")
        L += ["", "Ownership data entered:", ""]
        L += [f"- {e['owner']} -> {e['owned']}: {e['pct'] if e['pct'] is not None else 'unknown'}% {('(' + e['note'] + ')') if e['note'] else ''}" for e in u["edges"]]
        if u["flags"]:
            L += ["", "Flags:", ""] + [f"- {f}" for f in u["flags"]]
        L.append("")
    L += ["## Manual checks (not automated; record the outcome in the case notes)", ""]
    L += [f"- [ ] {m['label']}: {m['url']}" for m in r.get("manual_checks", [])]
    L += ["", "---", "Prepared with UBO Desk (local). Data from OpenSanctions is CC BY-NC 4.0; ICIJ Offshore Leaks data is "
          "ODbL/CC BY-SA and presence in it does not imply wrongdoing."]
    return "\n".join(L)
