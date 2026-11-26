"""Local screening index (SQLite) for bulk lists: OpenSanctions, OFAC, EU.

One row per listed entity, plus an inverted index of name words and their
phonetic keys so a search touches a few hundred candidates, not millions.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

from .match import compare, phonetic, tokens

csv.field_size_limit(sys.maxsize)

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
  eid INTEGER PRIMARY KEY,
  source TEXT, collection TEXT, ext_id TEXT, kind TEXT, caption TEXT,
  names TEXT, dob TEXT, countries TEXT, programs TEXT, details TEXT,
  identifiers TEXT, url TEXT, last_change TEXT
);
CREATE TABLE IF NOT EXISTS toks (tok TEXT, eid INTEGER);
CREATE TABLE IF NOT EXISTS datasets (
  name TEXT PRIMARY KEY, source_url TEXT, checksum TEXT, checksum_verified INTEGER,
  fetched_at TEXT, published_at TEXT, rows INTEGER, licence TEXT
);
"""

KIND_OS = {"Person": "person", "Organization": "org", "Company": "org", "LegalEntity": "org",
           "PublicBody": "org"}


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), check_same_thread=False, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")  # searches keep reading while a sync writes
    con.executescript(SCHEMA)
    return con


def _index_tokens(names: list[str], kind: str) -> set[str]:
    out = set()
    for n in names:
        for t in tokens(n, kind):
            out.add(t)
            p = phonetic(t)
            if len(p) > 1:
                out.add("~" + p)
    return out


class Writer:
    """Replaces every row of one source, inside one transaction."""

    def __init__(self, con: sqlite3.Connection, source: str):
        self.con, self.source = con, source
        self.n = 0
        con.execute("DROP INDEX IF EXISTS toks_tok")
        con.execute("DELETE FROM toks WHERE eid IN (SELECT eid FROM entities WHERE source=?)", (source,))
        con.execute("DELETE FROM entities WHERE source=?", (source,))
        self.buf_tok: list[tuple[str, int]] = []

    def add(self, *, collection, ext_id, kind, caption, names, dob="", countries="",
            programs="", details="", identifiers="", url="", last_change=""):
        names = [n for n in dict.fromkeys(x.strip() for x in names) if n]
        if not names:
            return
        cur = self.con.execute(
            "INSERT INTO entities (source, collection, ext_id, kind, caption, names, dob, countries,"
            " programs, details, identifiers, url, last_change) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.source, collection, ext_id, kind, caption, json.dumps(names, ensure_ascii=False),
             dob, countries, programs, details[:2000], identifiers, url, last_change))
        eid = cur.lastrowid
        self.buf_tok.extend((t, eid) for t in _index_tokens(names[:40], kind))
        self.n += 1
        if len(self.buf_tok) > 200_000:
            self.flush()

    def flush(self):
        self.con.executemany("INSERT INTO toks VALUES (?,?)", self.buf_tok)
        self.buf_tok = []

    def close(self):
        self.flush()
        self.con.execute("CREATE INDEX IF NOT EXISTS toks_tok ON toks(tok)")
        self.con.commit()
        return self.n


# ------------------------------------------------------------------ loaders

def load_opensanctions(con, path: Path, collection: str) -> int:
    w = Writer(con, f"opensanctions:{collection}")
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            kind = KIND_OS.get(r["schema"], "other")
            names = [r["name"]] + [a for a in r["aliases"].split(";") if a]
            w.add(collection=collection, ext_id=r["id"], kind=kind, caption=r["name"], names=names,
                  dob=r["birth_date"], countries=r["countries"], programs=r["program_ids"],
                  details=f"{r['dataset']} | {r['sanctions']}", identifiers=r["identifiers"],
                  url=f"https://www.opensanctions.org/entities/{r['id']}/", last_change=r["last_change"])
    return w.close()


def _clean(v: str) -> str:
    v = (v or "").strip()
    return "" if v == "-0-" else v


def load_ofac(con, sdn: Path, alt: Path) -> int:
    aliases = defaultdict(list)
    with open(alt, newline="", encoding="latin-1") as f:
        for row in csv.reader(f):
            if len(row) >= 4 and row[0].strip().isdigit():
                aliases[row[0].strip()].append(_clean(row[3]))
    w = Writer(con, "ofac")
    with open(sdn, newline="", encoding="latin-1") as f:
        for row in csv.reader(f):
            if len(row) < 12 or not row[0].strip().isdigit():
                continue
            ent, name, typ, prog = row[0].strip(), _clean(row[1]), _clean(row[2]).lower(), _clean(row[3])
            remarks = _clean(row[11])
            kind = "person" if typ == "individual" else ("other" if typ in ("vessel", "aircraft") else "org")
            dob = ";".join(re.findall(r"DOB ([^;.]+)", remarks))
            w.add(collection="sanctions", ext_id=ent, kind=kind, caption=name,
                  names=[name] + aliases.get(ent, []), dob=dob, programs=prog,
                  details=f"US OFAC SDN [{prog}] {remarks}",
                  url=f"https://sanctionssearch.ofac.treas.gov/Details.aspx?id={ent}")
    return w.close()


def load_eu(con, path: Path) -> int:
    grouped: dict[str, dict] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f, delimiter=";"):
            lid = r.get("Entity_LogicalId", "")
            if not lid:
                continue
            g = grouped.setdefault(lid, {"names": [], "dob": set(), "countries": set(), "r": r})
            if r.get("NameAlias_WholeName"):
                g["names"].append(r["NameAlias_WholeName"])
            if r.get("BirthDate_BirthDate"):
                g["dob"].add(r["BirthDate_BirthDate"])
            for k in ("Citizenship_CountryIso2Code", "Address_CountryIso2Code"):
                if r.get(k):
                    g["countries"].add(r[k].lower())
    w = Writer(con, "eu")
    for lid, g in grouped.items():
        r = g["r"]
        kind = {"person": "person", "enterprise": "org"}.get(r.get("Entity_SubjectType_ClassificationCode", ""), "other")
        w.add(collection="sanctions", ext_id=lid, kind=kind, caption=(g["names"] or [lid])[0],
              names=g["names"], dob=";".join(sorted(g["dob"])), countries=";".join(sorted(g["countries"])),
              programs=r.get("Entity_Regulation_Programme", ""),
              details=f"EU FSF {r.get('Entity_EU_ReferenceNumber', '')} {r.get('Entity_Regulation_NumberTitle', '')} {r.get('Entity_Remark', '')}",
              url=r.get("Entity_Regulation_PublicationUrl", ""))
    return w.close()


# ------------------------------------------------------------------ search

def search(con, query: dict, min_score: float = 75.0, limit: int = 50) -> list[dict]:
    kind = query.get("kind") or "any"
    qt = tokens(query["name"], kind)
    keys = set(qt) | {"~" + phonetic(t) for t in qt if len(phonetic(t)) > 1}
    if not keys:
        return []
    hits: Counter = Counter()
    for k in keys:
        df = con.execute("SELECT COUNT(*) FROM toks WHERE tok=?", (k,)).fetchone()[0]
        if df > 40_000 and len(keys) > 2:
            continue  # a very common word adds noise, not evidence
        for (eid,) in con.execute("SELECT eid FROM toks WHERE tok=?", (k,)):
            hits[eid] += 1
    out = []
    cols = [d[0] for d in con.execute("SELECT * FROM entities LIMIT 0").description]
    for eid, _ in hits.most_common(600):
        row = con.execute("SELECT * FROM entities WHERE eid=?", (eid,)).fetchone()
        rec = dict(zip(cols, row))
        rec["names"] = json.loads(rec["names"])
        s, why = compare(query, rec)
        if s >= min_score:
            rec["score"], rec["why"] = s, why
            out.append(rec)
    out.sort(key=lambda r: -r["score"])
    return out[:limit]


def dataset_status(con) -> list[dict]:
    cols = ["name", "source_url", "checksum", "checksum_verified", "fetched_at", "published_at", "rows", "licence"]
    return [dict(zip(cols, r)) for r in con.execute(f"SELECT {','.join(cols)} FROM datasets ORDER BY name")]
