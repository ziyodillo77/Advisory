"""Download, verify and index the bulk lists.

Official lists (free for any use):
  - US OFAC SDN list (SDN.CSV + ALT.CSV), Treasury Sanctions List Service
  - EU Financial Sanctions Files (consolidated list, CSV)
OpenSanctions collections (aggregates UN, UK, BIS, Canada, Switzerland, ... and
wanted/crime, debarment and PEP data). LICENCE: CC BY-NC 4.0, free for
non-commercial use only; business use needs a licence from opensanctions.org.
OpenSanctions publishes a SHA-1 per file and we verify it before indexing.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import urllib.request
from pathlib import Path

from . import index
from .net import context

UA = "UBO-Desk/1.0 (local due-diligence tool)"
OS_BASE = "https://data.opensanctions.org/datasets/latest/{c}/index.json"
OFAC_SDN = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV"
OFAC_ALT = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/ALT.CSV"
EU_FSF = "https://webgate.ec.europa.eu/fsd/fsf/public/files/csvFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw"

OS_COLLECTIONS = {
    "sanctions": "Sanctions lists worldwide (UN, UK, EU, US incl. BIS, CH, CA, AU, ...)",
    "crime": "Wanted / criminal-interest lists published by law enforcement",
    "debarment": "Procurement debarment (World Bank, ADB, US SAM, ...)",
    "peps": "Politically exposed persons (large, about 180 MB)",
}
DEFAULT_OS = ["sanctions", "crime", "debarment"]


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _download(url: str, dest: Path, log) -> tuple[str, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    sha1, sha256 = hashlib.sha1(), hashlib.sha256()
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(req, timeout=120, context=context()) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            sha1.update(chunk)
            sha256.update(chunk)
            got += len(chunk)
            if got - last > 20 << 20:
                last = got
                log(f"  {dest.name}: {got >> 20} MB" + (f" of {total >> 20} MB" if total else ""))
    tmp.replace(dest)
    return sha1.hexdigest(), sha256.hexdigest()


def _record(con, name, url, checksum, verified, published, rows, licence):
    con.execute("INSERT OR REPLACE INTO datasets VALUES (?,?,?,?,?,?,?,?)",
                (name, url, checksum, int(verified), _now(), published, rows, licence))
    con.commit()


def sync(data_dir: Path, collections=None, official=True, log=print) -> list[str]:
    collections = DEFAULT_OS if collections is None else collections
    con = index.connect(data_dir / "index.sqlite")
    done, raw = [], data_dir / "raw"
    if official:
        try:
            log("OFAC SDN: downloading")
            _, h1 = _download(OFAC_SDN, raw / "ofac_sdn.csv", log)
            _, h2 = _download(OFAC_ALT, raw / "ofac_alt.csv", log)
            n = index.load_ofac(con, raw / "ofac_sdn.csv", raw / "ofac_alt.csv")
            _record(con, "ofac", OFAC_SDN, f"sha256:{h1[:16]}/{h2[:16]}", False, "", n, "US public domain")
            log(f"OFAC SDN: {n} entries indexed")
            done.append("ofac")
        except Exception as e:  # keep going: one failed list must not block the rest
            log(f"OFAC SDN: FAILED {e}")
        try:
            log("EU FSF: downloading")
            _, h = _download(EU_FSF, raw / "eu_fsf.csv", log)
            n = index.load_eu(con, raw / "eu_fsf.csv")
            _record(con, "eu", EU_FSF.split("?")[0], f"sha256:{h[:16]}", False, "", n, "EU, free reuse")
            log(f"EU FSF: {n} entries indexed")
            done.append("eu")
        except Exception as e:
            log(f"EU FSF: FAILED {e}")
    for c in collections:
        try:
            req = urllib.request.Request(OS_BASE.format(c=c), headers={"User-Agent": UA})
            meta = json.load(urllib.request.urlopen(req, timeout=60, context=context()))
            res = next(r for r in meta["resources"] if r["name"] == "targets.simple.csv")
            log(f"OpenSanctions {c}: downloading {res['size'] >> 20} MB")
            dest = raw / f"os_{c}.csv"
            sha1, _ = _download(res["url"], dest, log)
            if sha1 != res["checksum"]:
                raise ValueError(f"checksum mismatch: got {sha1}, published {res['checksum']}")
            log(f"OpenSanctions {c}: checksum OK, indexing")
            n = index.load_opensanctions(con, dest, c)
            _record(con, f"opensanctions:{c}", res["url"], f"sha1:{sha1}", True,
                    meta.get("updated_at", ""), n, "CC BY-NC 4.0 (commercial use needs a licence)")
            log(f"OpenSanctions {c}: {n} entities indexed")
            done.append(c)
        except Exception as e:
            log(f"OpenSanctions {c}: FAILED {e}")
    con.close()
    return done
