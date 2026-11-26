"""Beneficial-ownership calculator.

Input: ownership edges {owner, owned, pct (0-100 or None), kind of owner
('person' | 'org'), note}. Output, for every natural person above the target:
  - effective (look-through) ownership: sum over every ownership path of the
    product of the percentages on that path (multi-path aware);
  - control: True when every link on some path is > 50% (majority-control
    chain), which many regimes treat as control whatever the multiplied %;
plus structural red flags (circular ownership, unknown percentages, nominee
or bearer wording, no person at or above the threshold).
"""

from __future__ import annotations

import re
from collections import defaultdict

NOMINEE = re.compile(r"\b(nominee\w*|trust\w*|bearer|foundation|stiftung|fiduciar\w*|custodian\w*|on behalf)\b", re.I)


def compute(edges: list[dict], target: str, threshold: float = 25.0, max_depth: int = 12) -> dict:
    owners = defaultdict(list)      # owned -> [(owner, pct, edge)]
    kinds = {}
    for e in edges:
        o, d = e["owner"].strip(), e["owned"].strip()
        if not o or not d:
            continue
        pct = e.get("pct")
        pct = None if pct in (None, "") else float(pct)
        if pct is not None and not 0 <= pct <= 100:
            raise ValueError(f"percentage out of range for {o} -> {d}: {pct}")
        owners[d].append((o, pct, e))
        if e.get("kind"):
            kinds[o] = e["kind"]

    flags: list[str] = []
    for d, lst in owners.items():
        known = sum(p for _, p, _ in lst if p is not None)
        if known > 100.0001:
            flags.append(f"Shares in '{d}' add up to {known:g}% (over 100%): data error or double counting.")

    eff = defaultdict(float)          # person -> effective %
    unknown_paths = defaultdict(int)  # person -> paths with an unknown %
    control = defaultdict(bool)
    paths = defaultdict(list)
    cycles = set()

    def walk(node, share, majority, path, has_unknown):
        if len(path) > max_depth:
            flags.append(f"Chain deeper than {max_depth} levels above '{target}': stopped.")
            return
        ups = owners.get(node, [])
        if not ups:
            return
        for o, pct, _ in ups:
            if o in path:
                cycles.add(" -> ".join(path[path.index(o):] + [o]))
                continue
            f = (pct / 100.0) if pct is not None else 0.0
            new_share = share * f
            new_major = majority and (pct is not None and pct > 50)
            unk = has_unknown or pct is None
            if kinds.get(o) == "person" or o not in owners:  # a person, or the top of a chain
                eff[o] += new_share
                control[o] = control[o] or new_major
                if unk:
                    unknown_paths[o] += 1
                paths[o].append({"path": list(reversed(path + [o])), "pct": None if unk else round(new_share * 100, 4)})
            if o in owners:
                walk(o, new_share, new_major, path + [o], unk)

    walk(target, 1.0, True, [target], False)

    people = []
    for p in sorted(eff, key=lambda x: -eff[x]):
        is_person = kinds.get(p, "person") != "org"  # owner type not given: treated as a person
        pct = round(eff[p] * 100, 4)
        reasons = []
        if pct >= threshold:
            reasons.append(f"owns {pct:g}% indirectly/directly (threshold {threshold:g}%)")
        if control[p]:
            reasons.append("majority-control chain (>50% at every level)")
        if unknown_paths[p]:
            reasons.append(f"{unknown_paths[p]} path(s) with unknown %: true share may be higher")
        if NOMINEE.search(p):
            reasons.append("name suggests nominee / trust / bearer arrangement: look through it")
        people.append({"name": p, "is_natural_person": is_person, "effective_pct": pct, "control": control[p],
                       "ubo": is_person and (pct >= threshold or control[p]), "paths": paths[p], "notes": reasons})

    ubos = [x for x in people if x["ubo"]]
    top_orgs = [x for x in people if not x["is_natural_person"]]
    if cycles:
        flags.append("Circular ownership: " + "; ".join(sorted(cycles)))
    if top_orgs:
        flags.append("Ownership chain ends at a company, not a person: " + ", ".join(x["name"] for x in top_orgs)
                     + ". Its owners are unknown (opacity).")
    if not ubos:
        flags.append(f"No natural person reaches {threshold:g}% or control. Identify the senior managing official "
                     "and document why no UBO was found.")
    for x in people:
        if NOMINEE.search(x["name"]):
            flags.append(f"Possible nominee/trust/bearer layer: '{x['name']}'.")
    return {"target": target, "threshold": threshold, "owners": people, "ubos": ubos, "flags": flags,
            "edges": [{"owner": o, "owned": d, "pct": p, "note": e.get("note", "")}
                      for d, lst in owners.items() for o, p, e in lst]}
