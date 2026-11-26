#!/usr/bin/env python3
"""Download, checksum-verify and index the screening lists into data/index.sqlite.

  python3 scripts/sync_datasets.py               # OFAC + EU + OpenSanctions sanctions, crime, debarment
  python3 scripts/sync_datasets.py --peps        # also PEPs (about 180 MB)
  python3 scripts/sync_datasets.py --official-only   # OFAC + EU only (no OpenSanctions licence needed)
"""
import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from ubo import sync  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--peps", action="store_true")
ap.add_argument("--official-only", action="store_true")
a = ap.parse_args()
cols = [] if a.official_only else sync.DEFAULT_OS + (["peps"] if a.peps else [])
data = Path(os.environ.get("UBO_DESK_DATA") or HERE / "data")
done = sync.sync(data, cols, official=True)
print("completed:", ", ".join(done) or "nothing")
sys.exit(0 if done else 1)
