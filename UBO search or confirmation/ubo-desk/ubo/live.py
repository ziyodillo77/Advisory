"""Live connectors: public APIs queried at search time.

Rules every connector follows:
  - Only the fixed URL templates in this file are requested (not an open proxy).
  - A blocked, rate-limited or failed source returns status 'failed'/'blocked'
    with the reason. It is never reported as 'no hits'.
  - Sites that block automated access (INTERPOL, often FBI) are not worked
    around: they become manual links the analyst opens in a browser.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from .match import name_score, normalize
from .net import context

UA = "UBO-Desk/1.0 (local due-diligence tool)"
TIMEOUT = 20
ADVERSE_EN = ["fraud", "bribery", "money laundering", "sanctions", "corruption", "indicted",
              "convicted", "embezzlement", "arrested", "lawsuit", "investigation", "smuggling"]
ADVERSE_RU = ["мошенничество", "взятка", "отмывание", "коррупция", "уголовное дело", "арест", "санкции"]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _get(url, headers=None, data=None, method=None):
    h = {"User-Agent": UA, "Accept": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h, data=data, method=method)
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=context()) as r:
        return r.read()


def _result(source, url, hits=None, status="ok", note="", extra=None):
    d = {"source": source, "status": status, "retrieved_at": now(), "url": url,
         "hits": hits or [], "note": note}
    if extra:
        d.update(extra)
    return d


def _fail(source, url, e):
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (401, 403):
            return _result(source, url, status="blocked", note=f"HTTP {e.code}: the site refused automated access; check it manually")
        if e.code == 429:
            return _result(source, url, status="failed", note="HTTP 429 rate-limited; try again in a minute")
        return _result(source, url, status="failed", note=f"HTTP {e.code}")
    return _result(source, url, status="failed", note=f"{type(e).__name__}: {e}")


def adverse_terms(text: str) -> list[str]:
    t = (text or "").lower()
    return [w for w in ADVERSE_EN + ADVERSE_RU if w in t]


# ------------------------------------------------------------------ ICIJ

def icij(q):
    url = "https://offshoreleaks.icij.org/api/v1/reconcile"
    try:
        body = json.dumps({"queries": {"q0": {"query": q["name"]}}}).encode()
        res = json.loads(_get(url, {"Content-Type": "application/json"}, body, "POST"))["q0"]["result"]
        hits = []
        for r in res:
            typ = (r.get("types") or [{}])[0].get("name", "")
            if typ == "Address":
                continue
            kind = "org" if typ == "Entity" else "person" if typ == "Officer" else "any"
            s, why = name_score(q["name"], r["name"], q.get("kind") or "any")
            if q.get("kind") in ("person", "org") and kind in ("person", "org") and kind != q["kind"]:
                s -= 20
                why.append("node type differs -20")
            if s < 75:
                continue
            hits.append({"id": f"icij:{r['id']}", "title": r["name"], "subtitle": f"{typ}: {r.get('description', '')}",
                         "url": f"https://offshoreleaks.icij.org/nodes/{r['id']}", "score": round(s, 1), "why": why,
                         "pillar": "offshore"})
        return _result("ICIJ Offshore Leaks", url, hits,
                       note="Being in the Offshore Leaks data does not mean wrongdoing; it is a link to review.")
    except Exception as e:
        return _fail("ICIJ Offshore Leaks", url, e)


# ------------------------------------------------------------------ GLEIF

def _gleif_parent(lei, rel):
    try:
        d = json.loads(_get(f"https://api.gleif.org/api/v1/lei-records/{lei}/{rel}"))["data"]
        return {"lei": d["id"], "name": d["attributes"]["entity"]["legalName"]["name"],
                "country": d["attributes"]["entity"]["legalAddress"]["country"]}
    except Exception:
        return None


def gleif(q):
    url = "https://api.gleif.org/api/v1/lei-records"
    if q.get("kind") == "person":
        return _result("GLEIF (LEI)", url, status="skipped", note="LEI covers legal entities only")
    try:
        qs = urllib.parse.urlencode({"filter[fulltext]": q["name"], "page[size]": 10})
        data = json.loads(_get(f"{url}?{qs}"))["data"]
        hits, edges = [], []
        for d in data:
            e = d["attributes"]["entity"]
            name = e["legalName"]["name"]
            s, why = name_score(q["name"], name, "org")
            if s < 80:
                continue
            addr = e["legalAddress"]
            h = {"id": f"lei:{d['id']}", "title": name, "url": f"https://search.gleif.org/#/record/{d['id']}",
                 "subtitle": f"LEI {d['id']} | {e.get('jurisdiction', '')} | {e.get('status', '')} | "
                             f"{', '.join(addr.get('addressLines', []))}, {addr.get('city', '')} {addr.get('country', '')}",
                 "score": s, "why": why, "pillar": "registry", "country": addr.get("country", "")}
            if len(hits) < 2 and s >= 90:
                dp, up = _gleif_parent(d["id"], "direct-parent"), _gleif_parent(d["id"], "ultimate-parent")
                if dp:
                    h["subtitle"] += f" | direct parent: {dp['name']} ({dp['country']})"
                    edges.append({"owner": dp["name"], "owned": name, "pct": None, "kind": "org",
                                  "note": "GLEIF Level 2 accounting-consolidation parent; % not published"})
                if up and (not dp or up["lei"] != dp["lei"]):
                    h["subtitle"] += f" | ultimate parent: {up['name']} ({up['country']})"
                    edges.append({"owner": up["name"], "owned": dp["name"] if dp else name, "pct": None, "kind": "org",
                                  "note": "GLEIF ultimate consolidating parent; intermediate links may be missing"})
                if not dp and not up:
                    h["subtitle"] += " | no parent reported to GLEIF (reporting exception or none)"
            hits.append(h)
        return _result("GLEIF (LEI)", url, hits, extra={"ubo_edges": edges},
                       note="GLEIF Level 2 shows accounting parents, not natural-person UBOs.")
    except Exception as e:
        return _fail("GLEIF (LEI)", url, e)


# ------------------------------------------------------------------ Wikidata (PEP signal)

def _wd(params):
    params = dict(params, format="json")
    return json.loads(_get("https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(params)))


def wikidata(q):
    url = "https://www.wikidata.org/w/api.php"
    try:
        found = _wd({"action": "wbsearchentities", "search": q["name"], "language": "en", "limit": 7, "type": "item"})
        ids = [x["id"] for x in found.get("search", [])]
        if not ids:
            return _result("Wikidata (PEP / public role)", url)
        ents = _wd({"action": "wbgetentities", "ids": "|".join(ids), "props": "labels|descriptions|claims|aliases",
                    "languages": "en|ru|uz"})["entities"]
        pos_ids, rows = set(), []
        for qid in ids:
            e = ents.get(qid, {})
            claims = e.get("claims", {})
            is_person = any(c["mainsnak"].get("datavalue", {}).get("value", {}).get("id") == "Q5"
                            for c in claims.get("P31", []))
            if q.get("kind") == "person" and not is_person:
                continue
            if q.get("kind") == "org" and is_person:
                continue
            labels = [v["value"] for v in e.get("labels", {}).values()]
            labels += [a["value"] for v in e.get("aliases", {}).values() for a in v]
            best, why = 0, []
            for l in labels or [qid]:
                s, w = name_score(q["name"], l, q.get("kind") or "any")
                if s > best:
                    best, why = s, [f"label '{l}'"] + w
            if best < 85:
                continue
            positions = []
            for c in claims.get("P39", []):
                pid = c["mainsnak"].get("datavalue", {}).get("value", {}).get("id")
                if pid:
                    pos_ids.add(pid)
                    ends = [x["datavalue"]["value"]["time"][1:5] for x in c.get("qualifiers", {}).get("P582", []) if "datavalue" in x]
                    positions.append((pid, ends[0] if ends else ""))
            dob = [c["mainsnak"]["datavalue"]["value"]["time"][1:11] for c in claims.get("P569", []) if "datavalue" in c["mainsnak"]]
            rows.append((qid, e, best, why, positions, dob))
        names = {}
        if pos_ids:
            got = _wd({"action": "wbgetentities", "ids": "|".join(list(pos_ids)[:50]), "props": "labels", "languages": "en"})
            names = {k: v.get("labels", {}).get("en", {}).get("value", k) for k, v in got["entities"].items()}
        hits = []
        for qid, e, best, why, positions, dob in rows:
            label = e.get("labels", {}).get("en", {}).get("value") or next(iter(e.get("labels", {}).values()), {}).get("value", qid)
            desc = e.get("descriptions", {}).get("en", {}).get("value", "")
            pos_txt = "; ".join(f"{names.get(p, p)}" + (f" (until {end})" if end else " (current or no end date)") for p, end in positions[:8])
            if dob and q.get("dob"):
                if dob[0][:4] == q["dob"][:4]:
                    best = min(100, best + 5); why.append("birth year matches +5")
                else:
                    best -= 25; why.append(f"birth year differs ({dob[0][:4]}) -25")
            hits.append({"id": f"wd:{qid}", "title": label, "url": f"https://www.wikidata.org/wiki/{qid}",
                         "subtitle": desc + (f" | born {dob[0]}" if dob else "") + (f" | positions: {pos_txt}" if pos_txt else ""),
                         "score": round(best, 1), "why": why, "pillar": "pep" if positions else "profile"})
        return _result("Wikidata (PEP / public role)", url, hits,
                       note="Public-office holders from Wikidata. Not a complete PEP list: family and close associates are rarely covered.")
    except Exception as e:
        return _fail("Wikidata (PEP / public role)", url, e)


# ------------------------------------------------------------------ Adverse media

def gdelt(q):
    terms = " OR ".join(f'"{t}"' if " " in t else t for t in ADVERSE_EN[:8])
    query = f'"{q["name"]}" ({terms})'
    url = "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(
        {"query": query, "mode": "artlist", "format": "json", "maxrecords": 30, "timespan": "3months", "sort": "datedesc"})
    try:
        raw = _get(url)
        try:
            arts = json.loads(raw).get("articles", [])
        except ValueError:
            return _result("GDELT news (3 months)", url, status="failed", note=raw[:200].decode("utf-8", "replace"))
        nq = set(normalize(q["name"]).split())
        hits = [{"id": f"gdelt:{a['url']}", "title": a.get("title", ""), "url": a["url"],
                 "subtitle": f"{a.get('domain', '')} | {a.get('seendate', '')[:8]} | {a.get('language', '')}",
                 "score": None, "pillar": "media",
                 "why": (["full name in headline"] if nq and nq <= set(normalize(a.get("title", "")).split()) else [])
                        + [f"adverse terms: {', '.join(adverse_terms(a.get('title', ''))) or 'in article body'}"]}
                for a in arts]
        return _result("GDELT news (3 months)", url, hits, note="GDELT searches only about the last 3 months.")
    except Exception as e:
        return _fail("GDELT news (3 months)", url, e)


def news_rss(q, lang="en"):
    words = ADVERSE_EN if lang == "en" else ADVERSE_RU
    terms = " OR ".join(f'"{t}"' if " " in t else t for t in words)
    params = {"q": f'"{q["name"]}" ({terms})', "hl": "en-US" if lang == "en" else "ru",
              "gl": "US" if lang == "en" else "RU", "ceid": "US:en" if lang == "en" else "RU:ru"}
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)
    label = f"News RSS ({lang.upper()} adverse terms)"
    try:
        root = ET.fromstring(_get(url, {"Accept": "application/rss+xml"}))
        nq = set(normalize(q["name"]).split())
        hits = []
        for it in root.iter("item"):
            title = it.findtext("title") or ""
            named = nq and nq <= set(normalize(title).split())
            hits.append({"id": f"rss:{it.findtext('link')}", "title": title, "url": it.findtext("link"),
                         "subtitle": f"{it.findtext('source') or ''} | {it.findtext('pubDate') or ''}",
                         "score": None, "pillar": "media",
                         "why": [("full name in headline" if named else "name in article text, check it is the same person/company")]
                                + ([f"adverse terms in headline: {', '.join(adverse_terms(title))}"] if adverse_terms(title) else [])})
        return _result(label, url, hits[:30], note="Search-engine news results: headline matches still need reading.")
    except Exception as e:
        return _fail(label, url, e)


# ------------------------------------------------------------------ SEC EDGAR

def edgar(q):
    url = "https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode({"q": f'"{q["name"]}"'})
    ua = os.environ.get("SEC_USER_AGENT") or UA
    try:
        d = json.loads(_get(url, {"User-Agent": ua}))
        hits = []
        for h in d.get("hits", {}).get("hits", [])[:20]:
            s = h["_source"]
            adsh, fname = h["_id"].split(":", 1)
            cik = (s.get("ciks") or [""])[0].lstrip("0")
            form = s.get("form") or s.get("file_type", "")
            hits.append({"id": f"sec:{h['_id']}", "title": f"{form} | {', '.join(s.get('display_names', [])[:2])}",
                         "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/{fname}",
                         "subtitle": f"filed {s.get('file_date', '')}", "score": None, "pillar": "registry",
                         "why": ["name appears in filing text"] + (["beneficial-ownership filing (13D/13G)"] if "13" in form and ("D" in form or "G" in form) else [])})
        total = d.get("hits", {}).get("total", {}).get("value", len(hits))
        return _result("SEC EDGAR full text", url, hits, note=f"{total} filings mention the name (first 20 shown).")
    except Exception as e:
        return _fail("SEC EDGAR full text", url, e)


# ------------------------------------------------------------------ FBI (person only)

def fbi(q):
    url = "https://api.fbi.gov/wanted/v1/list?" + urllib.parse.urlencode({"title": q["name"]})
    if q.get("kind") == "org":
        return _result("FBI Wanted", url, status="skipped", note="persons only")
    try:
        d = json.loads(_get(url))
        hits = []
        for it in d.get("items", []):
            s, why = name_score(q["name"], it.get("title", ""), "person")
            if s >= 80:
                hits.append({"id": f"fbi:{it['uid']}", "title": it.get("title", ""), "url": it.get("url", ""),
                             "subtitle": f"{', '.join(it.get('subjects') or [])} | {(it.get('description') or '')[:200]}",
                             "score": s, "why": why, "pillar": "crime"})
        return _result("FBI Wanted", url, hits)
    except Exception as e:
        return _fail("FBI Wanted", url, e)


# ------------------------------------------------------------------ keyed (optional)

def companies_house(q):
    key = os.environ.get("COMPANIES_HOUSE_API_KEY")
    kind = "officers" if q.get("kind") == "person" else "companies"
    url = f"https://api.company-information.service.gov.uk/search/{kind}"
    if not key:
        return _result("UK Companies House", url, status="skipped", note="set COMPANIES_HOUSE_API_KEY (free) in .env")
    try:
        auth = base64.b64encode(f"{key}:".encode()).decode()
        d = json.loads(_get(f"{url}?{urllib.parse.urlencode({'q': q['name'], 'items_per_page': 20})}", {"Authorization": f"Basic {auth}"}))
        hits = []
        for it in d.get("items", []):
            s, why = name_score(q["name"], it.get("title", ""), q.get("kind") or "any")
            if s >= 80:
                hits.append({"id": f"ch:{it.get('links', {}).get('self', '')}", "title": it.get("title", ""),
                             "url": "https://find-and-update.company-information.service.gov.uk" + it.get("links", {}).get("self", ""),
                             "subtitle": it.get("description", "") or it.get("address_snippet", ""),
                             "score": s, "why": why, "pillar": "registry"})
        return _result("UK Companies House", url, hits,
                       note="For a company, open its 'People with significant control' page for the UK UBO register.")
    except Exception as e:
        return _fail("UK Companies House", url, e)


def opencorporates(q):
    tok = os.environ.get("OPENCORPORATES_API_TOKEN")
    kind = "officers" if q.get("kind") == "person" else "companies"
    url = f"https://api.opencorporates.com/v0.4/{kind}/search"
    if not tok:
        return _result("OpenCorporates", url, status="skipped", note="set OPENCORPORATES_API_TOKEN in .env (paid / approved access)")
    try:
        d = json.loads(_get(f"{url}?{urllib.parse.urlencode({'q': q['name'], 'api_token': tok, 'per_page': 20})}"))
        items = d.get("results", {}).get(kind, [])
        hits = []
        for it in items:
            o = it.get("company") or it.get("officer") or {}
            s, why = name_score(q["name"], o.get("name", ""), q.get("kind") or "any")
            if s >= 80:
                hits.append({"id": f"oc:{o.get('opencorporates_url', '')}", "title": o.get("name", ""),
                             "url": o.get("opencorporates_url", ""), "score": s, "why": why, "pillar": "registry",
                             "subtitle": f"{o.get('jurisdiction_code', '')} | {o.get('company_number', '') or o.get('position', '')} | {o.get('current_status', '') or ''}"})
        return _result("OpenCorporates", url, hits)
    except Exception as e:
        return _fail("OpenCorporates", url, e)


def courtlistener(q):
    tok = os.environ.get("COURTLISTENER_TOKEN")
    url = "https://www.courtlistener.com/api/rest/v4/search/"
    if not tok:
        return _result("CourtListener (US courts)", url, status="skipped", note="set COURTLISTENER_TOKEN (free account) in .env")
    try:
        d = json.loads(_get(f"{url}?{urllib.parse.urlencode({'q': chr(34) + q['name'] + chr(34)})}", {"Authorization": f"Token {tok}"}))
        hits = [{"id": f"cl:{r.get('absolute_url', '')}", "title": r.get("caseName", ""),
                 "url": "https://www.courtlistener.com" + r.get("absolute_url", ""),
                 "subtitle": f"{r.get('court', '')} | {r.get('dateFiled', '')}", "score": None,
                 "why": ["name in court opinion text"], "pillar": "litigation"} for r in d.get("results", [])[:20]]
        return _result("CourtListener (US courts)", url, hits, note=f"{d.get('count', len(hits))} results")
    except Exception as e:
        return _fail("CourtListener (US courts)", url, e)


CONNECTORS = [icij, gleif, wikidata, gdelt, news_rss, lambda q: news_rss(q, "ru"), edgar, fbi,
              companies_house, opencorporates, courtlistener]


def run_all(q, connectors=None):
    connectors = connectors or CONNECTORS
    with ThreadPoolExecutor(max_workers=len(connectors)) as ex:
        return list(ex.map(lambda f: f(q), connectors))


def manual_links(q, country=""):
    n = urllib.parse.quote(q["name"])
    nq = urllib.parse.quote(f'"{q["name"]}"')
    adverse = urllib.parse.quote(f'"{q["name"]}" (fraud OR bribery OR "money laundering" OR sanctions OR corruption OR arrested)')
    links = [
        ("INTERPOL Red Notices (public subset; blocks automated access)", "https://www.interpol.int/How-we-work/Notices/Red-Notices/View-Red-Notices"),
        ("FBI Most Wanted", f"https://www.fbi.gov/wanted"),
        ("OFAC Sanctions List Search (official)", "https://sanctionssearch.ofac.treas.gov/"),
        ("EU Sanctions Map", "https://www.sanctionsmap.eu/"),
        ("UK Sanctions List search", "https://search-uk-sanctions-list.service.gov.uk/"),
        ("UN Security Council consolidated list", "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list"),
        ("ICIJ Offshore Leaks (web, with graph)", f"https://offshoreleaks.icij.org/search?q={n}"),
        ("OpenSanctions (web)", f"https://www.opensanctions.org/search/?q={n}"),
        ("UK Companies House (incl. PSC register)", f"https://find-and-update.company-information.service.gov.uk/search?q={n}"),
        ("OpenCorporates", f"https://opencorporates.com/companies?q={n}"),
        ("GLEIF LEI search", f"https://search.gleif.org/#/search/simpleSearch={n}"),
        ("World Bank debarred firms", "https://www.worldbank.org/en/projects-operations/procurement/debarred-firms"),
        ("CourtListener (US courts)", f"https://www.courtlistener.com/?q={nq}"),
        ("Uzbekistan: orginfo.uz company profile (use STIR in the Havas supplier-check tool)", "https://orginfo.uz/"),
        ("Google adverse-media search", f"https://www.google.com/search?q={adverse}"),
        ("Yandex adverse-media search (CIS press)", f"https://yandex.com/search/?text={urllib.parse.quote(q['name'] + ' мошенничество OR уголовное дело OR взятка')}"),
        ("FATF high-risk and monitored jurisdictions", "https://www.fatf-gafi.org/en/countries/black-and-grey-lists.html"),
        ("CIA World Factbook (country background only)", "https://www.cia.gov/the-world-factbook/"),
    ]
    return [{"label": a, "url": b} for a, b in links]
