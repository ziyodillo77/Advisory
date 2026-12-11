#!/usr/bin/env python3
"""Uzbekistan Politics Desk: pull political news from rated sources, group the same
story across outlets, show how well each story is corroborated, and track the
signposts of a dated set of forecasts.

Python 3.9+ standard library only.

    python3 desk.py              # last 7 days, writes report.html and opens it
    python3 desk.py --days 14 --no-open
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import email.utils
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "Mozilla/5.0 (uz-politics-desk; local news reader)"
TIER_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "T": 4, "F": 5, "E": 6, "?": 7}
# Tiers whose feeds are not about Uzbekistan by default: an item must name the country.
NEEDS_UZ_TIERS = ("D", "T", "F", "E")
# Words that make an official item a record of the president being seen at work.
PRESIDENT_TERMS = ["mirziyoyev", "mirziyoev", "мирзиёев", "мирзиеев", "president", "президент", "prezident",
                   "davlat rahbari", "глава государства", "head of state"]
# An item from a foreign or aggregator feed must mention Uzbekistan to count.
UZ_TERMS = ["uzbek", "узбек", "o'zbek", "ozbek", "özbek", "tashkent", "ташкент", "toshkent",
            "mirziyoyev", "mirziyoev", "мирзиёев", "lidep", "лидеп", "karakalpak", "каракалпак", "qoraqalpog",
            "samarkand", "самарканд", "fergana", "фергана", "andijan", "андижан"]
STOP = set("the and for with from that this have will been were into over after about their says said amid new uzbekistan uzbek узбекистан узбекистана".split())


# ---------------------------------------------------------------- config

def load_config(root: Path = ROOT):
    sources = json.loads((root / "config" / "sources.json").read_text(encoding="utf-8"))
    forecasts = json.loads((root / "config" / "forecasts.json").read_text(encoding="utf-8"))
    return sources, forecasts


def norm(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    for ch in "‘’ʻʼ`´":
        text = text.replace(ch, "'")
    return re.sub(r"\s+", " ", text).strip()


def gnews_url(query: str, days: int, hl: str = "en", gl: str = "US") -> str:
    q = urllib.parse.quote(f"{query} when:{days}d")
    return f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={gl}:{hl}"


# ---------------------------------------------------------------- fetching

def fetch(url: str, timeout: int = 20, tries: int = 3) -> bytes:
    """GET with a short backoff: Google News answers 503/429 to bursts of queries."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or n == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if n == tries - 1:
                raise
        time.sleep(2 * (n + 1))
    raise RuntimeError("unreachable")


def parse_date(s: str | None):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def parse_feed(data: bytes) -> list[dict]:
    """RSS 2.0 or Atom -> list of {title, link, summary, published, outlet}."""
    root = ET.fromstring(data)
    items = []
    atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter("item"):
        src = it.find("source")
        items.append({
            "title": norm(it.findtext("title")),
            "link": (it.findtext("link") or "").strip(),
            "summary": norm(it.findtext("description"))[:400],
            "published": parse_date(it.findtext("pubDate")),
            "outlet": norm(src.text) if src is not None and src.text else None,
        })
    for it in root.iter(atom + "entry"):
        link = it.find(atom + "link")
        items.append({
            "title": norm(it.findtext(atom + "title")),
            "link": link.get("href", "") if link is not None else "",
            "summary": norm(it.findtext(atom + "summary") or it.findtext(atom + "content"))[:400],
            "published": parse_date(it.findtext(atom + "updated") or it.findtext(atom + "published")),
            "outlet": None,
        })
    for i in items:  # Google News appends " - Outlet" to titles
        if i["outlet"] and i["title"].endswith(" - " + i["outlet"]):
            i["title"] = i["title"][: -len(i["outlet"]) - 3]
    return items


def collect(sources_cfg: dict, days: int, offline_dir: Path | None = None):
    """Fetch every source in parallel. Returns (items, status rows)."""
    def one(src):
        url = src.get("url") or gnews_url(src["query"], days, src.get("hl", "en"), src.get("gl", "US"))
        try:
            if offline_dir is not None:
                data = (offline_dir / f"{src['id']}.xml").read_bytes()
            else:
                data = fetch(url)
            got = parse_feed(data)
            return src, url, got, None
        except Exception as e:  # each source fails on its own, never the run
            return src, url, [], f"{type(e).__name__}: {e}"[:160]

    items, status = [], []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for src, url, got, err in ex.map(one, sources_cfg["sources"]):
            status.append({"id": src["id"], "name": src["name"], "tier": src["tier"], "url": url,
                           "ok": err is None, "error": err, "n_raw": len(got)})
            for g in got:
                g["source_id"], g["source_name"], g["source_tier"] = src["id"], src["name"], src["tier"]
                g["source_outlet"] = src.get("outlet")
                items.append(g)
    return items, status


# ---------------------------------------------------------------- analysis

def outlet_tier(item: dict, outlet_tiers: dict, aliases: dict) -> tuple[str, str]:
    """Canonical outlet name and its tier, so one outlet in two languages counts once.
    Aggregator hits from outlets not rated in sources.json get tier '?'."""
    if item["source_tier"] != "E":      # a direct feed or a site: query: the outlet is known
        return item.get("source_outlet") or item["source_name"], item["source_tier"]
    raw = item.get("outlet") or item["source_name"]
    outlet = aliases.get(raw, raw)
    return outlet, outlet_tiers.get(outlet, "?")


def has_any(text: str, kws) -> list[str]:
    return [k for k in kws if k in text]


def analyse(items: list[dict], sources_cfg: dict, fc: dict, days: int, now: dt.datetime | None = None):
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=days)
    outlet_tiers = {k: v for k, v in sources_cfg.get("outlet_tiers", {}).items() if not k.startswith("_")}
    aliases = {k: v for k, v in sources_cfg.get("aliases", {}).items() if not k.startswith("_")}
    topics = fc["topics"]

    kept, seen = [], set()
    for it in items:
        if it["published"] and it["published"] < since:
            continue
        # Kun.uz writes Uzbek Latin with ş/ç/ö/ğ; fold to the standard o'/g'/sh/ch spelling.
        text = (it["title"] + " " + it["summary"]).lower()
        for a, b in (("ş", "sh"), ("ç", "ch"), ("ö", "o'"), ("ğ", "g'")):
            text = text.replace(a, b)
        about_uz = bool(has_any(text, UZ_TERMS))
        if it["source_tier"] in NEEDS_UZ_TIERS and not about_uz:
            continue
        # Foreign-affairs words alone (e.g. a Kun.uz item about Russia and the UN) are
        # world news, not Uzbek politics: that topic needs Uzbekistan in the text.
        # A topic's "require" list must also match (e.g. health words count only next to the president).
        hits = [t for t, spec in topics.items()
                if has_any(text, spec["kw"]) and (about_uz or not spec.get("needs_uz"))
                and (not spec.get("require") or has_any(text, spec["require"]))]
        if not hits:
            continue
        key = it["link"] or it["title"]
        if key in seen:
            continue
        seen.add(key)
        it["outlet"], it["tier"] = outlet_tier(it, outlet_tiers, aliases)
        it["topics"], it["_text"] = hits, text
        kept.append(it)

    clusters = cluster(kept)
    signposts = {}
    for f in fc["forecasts"]:
        rows = []
        for it in kept:
            req = f.get("require")
            if req and not has_any(it["_text"], req):
                continue
            up, down = has_any(it["_text"], f.get("up", [])), has_any(it["_text"], f.get("down", []))
            if up or down:
                rows.append({"item": it, "dir": "up" if up and not down else "down" if down and not up else "mixed",
                             "kw": up + down})
        signposts[f["id"]] = rows

    # Topic trend: second half of the window against the first half.
    mid = now - dt.timedelta(days=days / 2)
    trend = {}
    for t, spec in topics.items():
        recent = sum(1 for i in kept if t in i["topics"] and i["published"] and i["published"] >= mid)
        earlier = sum(1 for i in kept if t in i["topics"] and i["published"] and i["published"] < mid)
        undated = sum(1 for i in kept if t in i["topics"] and not i["published"])
        trend[t] = {"label": spec["label"], "recent": recent, "earlier": earlier, "undated": undated}
    return kept, clusters, signposts, trend


def presence(items: list[dict], days: int, now: dt.datetime | None = None) -> dict:
    """Official (tier A) items that show the president at work, per day.

    Long silences in official coverage are the one health signal that does not depend
    on rumours. A gap is a prompt to look, not a finding: travel, holidays and
    pre-recorded addresses all produce gaps, and the state can publish old footage."""
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=days)
    seen = [i for i in items
            if i["source_tier"] == "A" and i["published"] and since <= i["published"] <= now
            and has_any((i["title"] + " " + i["summary"]).lower(), PRESIDENT_TERMS)]
    seen.sort(key=lambda i: i["published"])
    per_day = {}
    for i in seen:
        d = i["published"].date().isoformat()
        per_day[d] = per_day.get(d, 0) + 1
    # Gaps between items and from the last item to now. The stretch before the first item
    # is not counted: official feeds keep only a few days of history, so it measures feed depth.
    points = [i["published"] for i in seen] + [now]
    max_gap = max((y - x).total_seconds() / 86400 for x, y in zip(points, points[1:])) if seen else float(days)
    last = seen[-1] if seen else None
    return {"n": len(seen), "per_day": per_day, "last": last,
            "since_last_days": round((now - last["published"]).total_seconds() / 86400, 1) if last else None,
            "max_gap_days": round(max_gap, 1)}


CYR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюяўқғҳ",
               ["a", "b", "v", "g", "d", "e", "yo", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                "u", "f", "kh", "ts", "ch", "sh", "sh", "", "y", "", "e", "yu", "ya", "o", "q", "g", "h"]))
LAT = {"ş": "sh", "ç": "ch", "ö": "o", "ğ": "g", "x": "kh", "'": ""}


def tokens(title: str) -> set[str]:
    """Language-blind headline tokens: Cyrillic transliterated, words cut to a 5-letter
    stem, so 'Кремле', 'Kremlin' and 'Putin'/'Путин' meet across languages."""
    t = "".join(CYR.get(c, c) for c in title.lower())
    t = "".join(LAT.get(c, c) for c in t).replace("yo", "o").replace("iy", "i")
    words = re.findall(r"[a-z0-9]+", t)
    return {w[:5] for w in words if len(w) > 3 and w not in STOP and w[:5] not in STEM_STOP}


STEM_STOP = {"uzbek", "prezi", "presi", "minis", "otkhe", "about", "their", "glava", "rahba",
             # generic verbs and nouns that link unrelated diplomatic headlines
             "discu", "meets", "meeti", "agree", "signs", "expan", "appro", "intro", "coope", "relat",
             "devel", "count", "repub", "respu", "vstre", "sotru", "obsud"}


def cluster(items: list[dict], threshold: float = 0.3, max_gap_days: float = 3) -> list[dict]:
    """Greedy grouping of headlines that share at least two stems and a third of
    their stems, published within a few days of each other."""
    groups: list[dict] = []
    epoch = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    for it in sorted(items, key=lambda i: i["published"] or epoch, reverse=True):
        tk = tokens(it["title"])
        best = None
        for g in groups:
            if it["published"] and g["anchor"] and abs((g["anchor"] - it["published"]).days) > max_gap_days:
                continue
            inter = len(tk & g["tokens"])
            need = 2 if min(len(tk), len(g["first"])) <= 3 else 3
            if inter >= need and inter / (min(len(tk), len(g["first"])) or 1) >= 0.5 and inter / (len(tk | g["first"]) or 1) >= threshold:
                best = g
                break
        if best is None:
            groups.append({"tokens": set(tk), "first": set(tk), "anchor": it["published"], "items": [it]})
        else:
            best["items"].append(it)
            best["tokens"] |= tk
    for g in groups:
        g["outlets"] = sorted({i["outlet"] for i in g["items"]})
        g["tiers"] = sorted({i["tier"] for i in g["items"]}, key=TIER_ORDER.get)
        g["topics"] = sorted({t for i in g["items"] for t in i["topics"]})
        g["latest"] = max((i["published"] for i in g["items"] if i["published"]), default=None)
        g["status"] = corroboration(g)
    groups.sort(key=lambda g: (-len(g["outlets"]), -(g["latest"].timestamp() if g["latest"] else 0)))
    return groups


def corroboration(g: dict) -> str:
    if "A" in g["tiers"]:
        return "official"
    if len(g["outlets"]) >= 2:
        return "corroborated"
    if g["tiers"] == ["?"]:
        return "unknown-outlet"
    return "single-source"


# ---------------------------------------------------------------- report

STATUS_TEXT = {
    "official": ("Official", "Stated by a state source. Reliable for what the state says, not for what it leaves out."),
    "corroborated": ("Corroborated", "Reported by two or more different outlets."),
    "single-source": ("Single source", "One outlet only. A lead, not a fact."),
    "unknown-outlet": ("Unknown outlet", "Came through an aggregator from an outlet not in the source list. Check the outlet before using."),
}


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def fmt_date(d) -> str:
    return d.strftime("%d %b %Y") if d else "undated"


def render(fc, sources_cfg, status, kept, clusters, signposts, trend, days, now, pres=None) -> str:
    ok = sum(1 for s in status if s["ok"])
    tiers = sources_cfg["tiers"]

    fc_rows = []
    for f in fc["forecasts"]:
        sp = signposts[f["id"]]
        ups = sum(1 for r in sp if r["dir"] == "up")
        downs = sum(1 for r in sp if r["dir"] == "down")
        flag = ""
        if sp:
            flag = f'<span class="flag">{len(sp)} signpost hit{"s" if len(sp) != 1 else ""} ({ups} up, {downs} down): re-score</span>'
        ev = "".join(
            f'<li><span class="dir {r["dir"]}">{esc(r["dir"])}</span> <a href="{esc(r["item"]["link"])}" target="_blank" rel="noopener">{esc(r["item"]["title"])}</a> '
            f'<span class="meta">{esc(r["item"]["outlet"])} · tier {esc(r["item"]["tier"])} · {fmt_date(r["item"]["published"])} · matched: {esc(", ".join(r["kw"]))}</span></li>'
            for r in sp[:8])
        pct = round(f["p"] * 100)
        res = f.get("resolved")
        if res:   # keep the original probability next to the outcome, for calibration
            head = f'<span class="pct">{"YES" if res["outcome"] else "NO"}</span>'
            flag = f'<span class="flag">resolved {esc(res["date"])}; forecast was {pct}%</span>'
            res_html = (f'<p><b>Outcome:</b> {esc(res["note"])} '
                        + " · ".join(f'<a href="{esc(u)}" target="_blank" rel="noopener">{esc(urllib.parse.urlparse(u).netloc.replace("www.", ""))}</a>' for u in res.get("sources", []))
                        + "</p>")
        else:
            head, res_html = f'<span class="pct">{pct}%</span>', ""
        fc_rows.append(f"""
        <details class="fc">
          <summary>{head}<span class="q">{esc(f["question"])}</span>{flag}</summary>
          <div class="bar"><span style="width:{pct}%"></span></div>
          {res_html}<p><b>Why:</b> {esc(f["why"])}</p>
          <p class="meta">Horizon {esc(f["horizon"])} · scored {esc(fc["as_of"])}</p>
          {"<ul class='ev'>" + ev + "</ul>" if ev else "<p class='meta'>No signpost hits in this window.</p>"}
        </details>""")

    brief = "".join(
        f'<article class="card"><h3>{esc(b["title"])}</h3><p>{esc(b["text"])}</p><p class="meta">'
        + " · ".join(f'<a href="{esc(u)}" target="_blank" rel="noopener">{esc(urllib.parse.urlparse(u).netloc.replace("www.", ""))}</a>' for u in b["sources"])
        + "</p></article>" for b in fc["briefing"])

    trend_rows = "".join(
        f'<tr><td>{esc(v["label"])}</td><td class="n">{v["earlier"]}</td><td class="n">{v["recent"]}</td>'
        f'<td>{"▲" if v["recent"] > v["earlier"] * 1.5 and v["recent"] >= 3 else "▼" if v["earlier"] > v["recent"] * 1.5 and v["earlier"] >= 3 else "–"}</td></tr>'
        for v in sorted(trend.values(), key=lambda v: -(v["recent"] + v["earlier"])))

    story_rows = []
    for g in clusters[:150]:
        label, tip = STATUS_TEXT[g["status"]]
        lead = g["items"][0]
        others = "".join(
            f'<li><a href="{esc(i["link"])}" target="_blank" rel="noopener">{esc(i["title"])}</a> <span class="meta">{esc(i["outlet"])} · {esc(i["tier"])} · {fmt_date(i["published"])}</span></li>'
            for i in g["items"][1:])
        story_rows.append(f"""
        <div class="story" data-status="{g['status']}" data-topics="{' '.join(g['topics'])}">
          <div><span class="badge {g['status']}" title="{esc(tip)}">{label}</span>
            <a href="{esc(lead['link'])}" target="_blank" rel="noopener">{esc(lead['title'])}</a></div>
          <div class="meta">{esc(', '.join(g['outlets']))} · tiers {esc(''.join(g['tiers']))} · {fmt_date(g['latest'])} · {esc(', '.join(fc['topics'][t]['label'] for t in g['topics']))}</div>
          {"<ul>" + others + "</ul>" if others else ""}
        </div>""")

    src_rows = "".join(
        f'<tr><td>{esc(s["name"])}</td><td>{esc(s["tier"])}</td><td>{"ok" if s["ok"] else "<span class=err>failed</span>"}</td>'
        f'<td class="n">{s["n_raw"]}</td><td class="meta">{esc(s["error"] or "")}</td></tr>' for s in status)
    tier_rows = "".join(f'<tr><td><b>{k}</b></td><td>{esc(v["label"])}</td><td>{esc(v["use"])}</td></tr>' for k, v in tiers.items())
    if pres is None:
        pres_html = ""
    elif not pres["n"]:
        pres_html = ('<h2>President in official coverage</h2><p class="warn">No official item in this window shows the president at work. '
                     'Check that UzA and president.uz were read (Sources) before reading anything into this.</p>')
    else:
        days_row = " ".join(f'<span title="{esc(d)}: {n}">{esc(d[5:])}·{n}</span>' for d, n in sorted(pres["per_day"].items()))
        lp = pres["last"]
        alert = (f'<p class="warn">Longest gap in official coverage this window: {pres["max_gap_days"]} days. Check for travel or holidays, then for rumours.</p>'
                 if pres["max_gap_days"] >= 4 else "")
        pres_html = (f'<h2>President in official coverage</h2><p class="meta">Items from tier A sources (UzA, president.uz, MFA) that name the president, by day (UTC). '
                     f'A gap is a reason to look, not a finding: travel, holidays and pre-recorded addresses also cause gaps.</p>'
                     f'<p>{pres["n"]} items. Latest: <a href="{esc(lp["link"])}" target="_blank" rel="noopener">{esc(lp["title"])}</a> '
                     f'<span class="meta">{esc(lp.get("source_outlet") or lp["source_name"])} · {pres["since_last_days"]} days ago</span></p>'
                     f'<p class="meta">{days_row}</p>{alert}')
    topic_opts = "".join(f'<option value="{k}">{esc(v["label"])}</option>' for k, v in fc["topics"].items())
    warn = "" if ok == len(status) else f'<p class="warn">{len(status) - ok} of {len(status)} sources failed this run. Their silence below means nothing: see Sources.</p>'

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Uzbekistan Politics Desk</title>
<style>
:root{{--bg:#f7f7f5;--fg:#1d1d1b;--mut:#6b6b66;--card:#fff;--line:#e3e2dc;--acc:#0b6e69;--up:#b5442c;--down:#2a6fb0;--warn:#8a5a00}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151514;--fg:#ecebe6;--mut:#9a9992;--card:#1f1f1d;--line:#33332f;--acc:#4fb3ac;--up:#e0795f;--down:#73a7dc;--warn:#e0b45c}}}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,system-ui,Segoe UI,sans-serif}}
main{{max-width:1040px;margin:0 auto;padding:24px 16px 64px}} h1{{margin:0 0 4px;font-size:26px}} h2{{margin:36px 0 12px;font-size:19px;border-bottom:1px solid var(--line);padding-bottom:6px}}
h3{{margin:0 0 6px;font-size:16px}} a{{color:var(--acc)}} .meta{{color:var(--mut);font-size:13px}} .warn{{color:var(--warn);font-weight:600}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}} .card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}}
.card p{{margin:0 0 6px}} .fc{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-bottom:8px}}
.fc summary{{cursor:pointer;display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}} .pct{{font-weight:700;font-size:20px;min-width:52px;font-variant-numeric:tabular-nums}} .q{{flex:1;min-width:220px}}
.bar{{height:5px;background:var(--line);border-radius:3px;margin:8px 0}} .bar span{{display:block;height:100%;background:var(--acc);border-radius:3px}}
.flag{{font-size:12px;color:var(--warn);font-weight:600}} .ev{{padding-left:18px}} .ev li{{margin:4px 0}}
.dir{{font-size:11px;font-weight:700;text-transform:uppercase}} .dir.up{{color:var(--up)}} .dir.down{{color:var(--down)}} .dir.mixed{{color:var(--mut)}}
table{{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}} td,th{{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}} .n{{text-align:right;font-variant-numeric:tabular-nums}}
.story{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-bottom:8px}} .story ul{{margin:6px 0 0;padding-left:18px}}
.badge{{display:inline-block;font-size:11px;font-weight:700;border-radius:4px;padding:1px 6px;margin-right:6px;border:1px solid}} .badge.official{{color:var(--acc)}} .badge.corroborated{{color:var(--down)}} .badge.single-source{{color:var(--warn)}} .badge.unknown-outlet{{color:var(--up)}}
.filters{{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}} select{{font:inherit;padding:4px 8px;background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:6px}}
.err{{color:var(--up)}} .wrap{{overflow-x:auto}}
</style></head><body><main>
<h1>Uzbekistan Politics Desk</h1>
<p class="meta">Run {now.strftime("%d %b %Y %H:%M")} UTC · window {days} days · {ok}/{len(status)} sources read · {len(kept)} political items in {len(clusters)} stories · forecasts scored {esc(fc["as_of"])}</p>
{warn}
<h2>What is going on (as of {esc(fc["as_of"])})</h2><div class="grid">{brief}</div>
<h2>Forecasts</h2><p class="meta">{esc(fc["method"])}</p>{"".join(fc_rows)}
{pres_html}
<h2>Topic heat</h2><p class="meta">Political items in the first and second half of the window. ▲ = at least 1.5× more and at least 3 items.</p>
<div class="wrap"><table><tr><th>Topic</th><th class="n">Earlier</th><th class="n">Recent</th><th></th></tr>{trend_rows}</table></div>
<h2>Stories</h2>
<div class="filters"><select id="fs"><option value="">All corroboration levels</option><option value="official">Official</option><option value="corroborated">Corroborated</option><option value="single-source">Single source</option><option value="unknown-outlet">Unknown outlet</option></select>
<select id="ft"><option value="">All topics</option>{topic_opts}</select></div>
<div id="stories">{"".join(story_rows) or "<p class='meta'>No political items in this window.</p>"}</div>
<h2>Sources this run</h2><div class="wrap"><table><tr><th>Source</th><th>Tier</th><th>Status</th><th class="n">Items</th><th>Error</th></tr>{src_rows}</table></div>
<h2>How to read the tiers</h2><div class="wrap"><table>{tier_rows}</table></div>
<p class="meta">Absence of a story is not evidence: Uzbek domestic media rarely report detentions of senior officials until an official act exists, and state-aligned outlets skip embarrassing news. Not covered automatically: Telegram channels (where much Uzbek political news breaks first), court registries, the national legislation database lex.uz, and anything classified. The "intelligence" this tool sees is only what is published: statements of the Uzbek State Security Service, foreign governments and think tanks. Check those gaps by hand for anything that matters.</p>
</main><script>
const fs=document.getElementById('fs'),ft=document.getElementById('ft');
function f(){{document.querySelectorAll('.story').forEach(s=>{{const a=!fs.value||s.dataset.status===fs.value,b=!ft.value||s.dataset.topics.split(' ').includes(ft.value);s.style.display=a&&b?'':'none'}})}}
fs.onchange=f;ft.onchange=f;
</script></body></html>"""


def snapshot(path: Path, status, clusters, signposts, now, days):
    def item(i):
        return {k: (v.isoformat() if isinstance(v, dt.datetime) else v) for k, v in i.items() if not k.startswith("_")}
    out = {"run": now.isoformat(), "days": days, "sources": status,
           "stories": [{"status": g["status"], "outlets": g["outlets"], "topics": g["topics"], "items": [item(i) for i in g["items"]]} for g in clusters],
           "signposts": {k: [{"dir": r["dir"], "kw": r["kw"], "title": r["item"]["title"], "link": r["item"]["link"]} for r in v] for k, v in signposts.items()}}
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=7, help="look-back window in days (default 7)")
    ap.add_argument("--out", default=str(ROOT / "report.html"))
    ap.add_argument("--no-open", action="store_true", help="do not open the report in a browser")
    ap.add_argument("--offline", help="read <source id>.xml files from this folder instead of the web (testing)")
    a = ap.parse_args(argv)

    sources_cfg, fc = load_config()
    now = dt.datetime.now(dt.timezone.utc)
    items, status = collect(sources_cfg, a.days, Path(a.offline) if a.offline else None)
    kept, clusters, signposts, trend = analyse(items, sources_cfg, fc, a.days, now)
    pres = presence(items, a.days, now)

    out = Path(a.out)
    out.write_text(render(fc, sources_cfg, status, kept, clusters, signposts, trend, a.days, now, pres), encoding="utf-8")
    (ROOT / "data").mkdir(exist_ok=True)
    snapshot(ROOT / "data" / f"run-{now:%Y-%m-%d-%H%M}.json", status, clusters, signposts, now, a.days)

    failed = [s["name"] for s in status if not s["ok"]]
    print(f"{len(status) - len(failed)}/{len(status)} sources read; {len(kept)} political items in {len(clusters)} stories.")
    if failed:
        print("FAILED: " + "; ".join(failed))
    fired = {k: len(v) for k, v in signposts.items() if v}
    print("Signpost hits: " + (", ".join(f"{k}={n}" for k, n in fired.items()) if fired else "none"))
    if pres["n"]:
        print(f"President in official coverage: {pres['n']} items, latest {pres['since_last_days']} days ago, longest gap {pres['max_gap_days']} days.")
    else:
        print("President in official coverage: no items in this window (check that the official sources were read).")
    print(f"Report: {out}")
    if not a.no_open:
        webbrowser.open(out.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
