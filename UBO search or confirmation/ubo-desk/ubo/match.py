"""Name normalisation, transliteration and fuzzy matching.

Standard library only. Every score comes with a plain-language explanation,
because an analyst has to be able to say why two records were linked.
"""

from __future__ import annotations

import re
import unicodedata

# Cyrillic (Russian, Uzbek, Kazakh, Ukrainian) -> Latin, simplified BGN/PCGN.
_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # Uzbek / Kazakh / Ukrainian extras
    "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h", "ә": "a", "ө": "o", "ү": "u",
    "ұ": "u", "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ң": "ng",
}

# Legal-form words that carry no identifying value. Compared after normalisation.
ORG_SUFFIXES = {
    "llc", "ltd", "limited", "inc", "incorporated", "corp", "corporation", "co",
    "company", "gmbh", "ag", "sa", "sarl", "srl", "spa", "bv", "nv", "plc", "lp",
    "llp", "jsc", "ojsc", "cjsc", "pjsc", "ooo", "oao", "zao", "pao", "ao", "tov",
    "mchj", "mchzh", "aj", "azh", "xk", "khk", "qk", "ok", "fze", "fzco", "fzc", "fzllc", "dmcc", "pte",
    "pty", "kft", "sp", "zoo", "as", "oy", "ab", "aps", "sas", "sl", "lda", "ltda",
    "the", "of", "and",
}
TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "hon", "sheikh", "haji"}

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def translit(text: str) -> str:
    out = []
    for ch in text.lower():
        out.append(_CYR.get(ch, ch))
    return "".join(out)


def normalize(text: str, kind: str = "any") -> str:
    """Lower-case Latin, no accents, no punctuation, no legal-form words."""
    if not text:
        return ""
    t = translit(text)
    t = t.replace("‘", "").replace("’", "").replace("ʻ", "").replace("ʼ", "").replace("'", "").replace("`", "")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = _NON_ALNUM.sub(" ", t.lower())
    words = t.split()
    drop = set(TITLES)
    if kind != "person":
        drop |= ORG_SUFFIXES
    kept = [w for w in words if w not in drop]
    return " ".join(kept or words)


def tokens(text: str, kind: str = "any") -> list[str]:
    return [w for w in normalize(text, kind).split() if len(w) > 1]


_DIGRAPHS = [("shch", "s"), ("dzh", "j"), ("kh", "h"), ("zh", "j"), ("sh", "s"),
             ("ch", "c"), ("ts", "c"), ("ph", "f"), ("ck", "k"), ("gh", "g")]
_SINGLE = str.maketrans({"w": "v", "q": "k", "x": "h", "z": "s", "j": "j"})


def phonetic(token: str) -> str:
    """Coarse key that survives transliteration variants.

    Karimova / Karimowa -> krmv; Mirziyoyev / Mirziyoev -> mrsv;
    Muhammad / Mohammed -> mhmd. Leading vowel kept so 'Usmonov' != 'Smonov'.
    """
    t = token
    for a, b in _DIGRAPHS:
        t = t.replace(a, b)
    t = t.translate(_SINGLE)
    if not t:
        return ""
    head, rest = t[0], t[1:]
    rest = re.sub(r"[aeiouy]", "", rest)
    key = head + rest
    return re.sub(r"(.)\1+", r"\1", key)


def jaro_winkler(a: str, b: str) -> float:
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    rng = max(la, lb) // 2 - 1
    am, bm = [False] * la, [False] * lb
    m = 0
    for i, ca in enumerate(a):
        lo, hi = max(0, i - rng), min(i + rng + 1, lb)
        for j in range(lo, hi):
            if not bm[j] and b[j] == ca:
                am[i] = bm[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t, k = 0, 0
    for i in range(la):
        if am[i]:
            while not bm[k]:
                k += 1
            if a[i] != b[k]:
                t += 1
            k += 1
    jaro = (m / la + m / lb + (m - t / 2) / m) / 3
    p = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        p += 1
    return jaro + p * 0.1 * (1 - jaro)


def _token_sim(q: str, c: str) -> float:
    s = jaro_winkler(q, c)
    if len(q) > 2 and phonetic(q) == phonetic(c):
        s = max(s, 0.95)
    return s


def name_score(query: str, candidate: str, kind: str = "any") -> tuple[float, list[str]]:
    """0-100 similarity between two names, order-independent, with reasons."""
    qt, ct = tokens(query, kind), tokens(candidate, kind)
    if not qt or not ct:
        return 0.0, ["empty name after normalisation"]
    why: list[str] = []
    if " ".join(sorted(qt)) == " ".join(sorted(ct)):
        why.append("same words after normalisation (case, accents, script, legal form ignored)")
        return 100.0, why

    def directed(xs, ys):
        total, weight, notes = 0.0, 0.0, []
        for x in xs:
            best, bw = max(((_token_sim(x, y), y) for y in ys), key=lambda p: p[0])
            w = len(x)
            total += best * w
            weight += w
            if best < 1.0 and best >= 0.9:
                notes.append(f"'{x}' ~ '{bw}'")
            elif best < 0.85:
                notes.append(f"'{x}' has no counterpart (-12)")
        return total / weight, notes

    if "".join(qt) == "".join(ct) or "".join(sorted(qt)) == "".join(sorted(ct)):
        return 98.0, ["same letters, different word breaks"]
    fwd, n1 = directed(qt, ct)
    back, _ = directed(ct, qt)
    # The query's words must be present; extra words in a long official
    # name (patronymics, 'holding') cost less than missing ones.
    score = 0.7 * fwd + 0.3 * back
    # A distinctive query word with no counterpart (a different surname,
    # a different company name) is strong evidence of a different subject.
    missing = [x for x in qt if len(x) >= 3 and max(_token_sim(x, y) for y in ct) < 0.85]
    if missing:
        score -= 0.12 * len(missing)
    why.extend(n1[:4])
    if len(ct) > len(qt):
        why.append(f"candidate has {len(ct) - len(qt)} extra word(s)")
    return round(max(score, 0) * 100, 1), why


def year_of(date: str) -> str:
    m = re.search(r"(1[89]\d\d|20\d\d)", date or "")
    return m.group(1) if m else ""


def compare(query: dict, cand: dict) -> tuple[float, list[str]]:
    """Score a query {name, kind, dob, country} against a list record.

    cand: {names: [..], kind, dob (';'-joined), countries (';'-joined)}
    """
    kind = query.get("kind") or "any"
    best, why = 0.0, []
    for n in cand.get("names", []):
        s, w = name_score(query["name"], n, kind)
        if s > best:
            best, why = s, [f"best name: '{n}'"] + w
    adj = 0.0
    qk, ck = query.get("kind"), cand.get("kind")
    if qk in ("person", "org") and ck in ("person", "org") and qk != ck:
        adj -= 30
        why.append(f"type differs (query {qk}, record {ck}) -30")
    qy = year_of(query.get("dob", ""))
    if qy and cand.get("dob"):
        years = {year_of(d) for d in str(cand["dob"]).split(";") if year_of(d)}
        if years and qy in years:
            adj += 5
            why.append(f"birth year {qy} matches +5")
        elif years:
            adj -= 25
            why.append(f"birth year differs ({qy} vs {', '.join(sorted(years))}) -25")
    qc = (query.get("country") or "").lower().strip()
    if qc and cand.get("countries"):
        cs = {c.strip().lower() for c in str(cand["countries"]).split(";") if c.strip()}
        if qc in cs:
            adj += 3
            why.append(f"country {qc} matches +3")
    return max(0.0, min(100.0, round(best + adj, 1))), why
