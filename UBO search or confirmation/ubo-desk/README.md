# UBO Desk

Local screening for background checks, beneficial-ownership (UBO) tracing and enhanced due diligence. Python 3.9+ standard library only; nothing to install.

## Start

```bash
cd "UBO search or confirmation/ubo-desk"
python3 scripts/sync_datasets.py     # first time: downloads about 250 MB of lists (a few minutes)
python3 server.py                    # opens http://127.0.0.1:8790/
```

Or double-click `Start UBO Desk.command`. Refresh the lists from the **Data & sources** tab, or run the sync script again, at least weekly. Sanctions lists change several times a week.

`make test` runs the offline test suite (synthetic data only).

## What it checks

| Kind | Sources | How |
|---|---|---|
| Sanctions | US OFAC SDN (official), EU consolidated list (official), OpenSanctions `sanctions` (UN, UK, US BIS/State, CH, CA, AU, ...) | local index, fuzzy + transliteration |
| Law enforcement | OpenSanctions `crime` (wanted lists), FBI Wanted API | local + live |
| Debarment | OpenSanctions `debarment` (World Bank, ADB, US SAM, ...) | local |
| PEP | Wikidata public offices (live); OpenSanctions `peps` (optional, `--peps`) | live / local |
| Offshore leaks | ICIJ Offshore Leaks (Panama, Paradise, Pandora Papers, ...) | live API |
| Registries | GLEIF LEI + parent companies; UK Companies House, OpenCorporates (with keys); SEC EDGAR full text | live |
| Adverse media | GDELT (3 months), news RSS in English and Russian | live |
| Courts | CourtListener (with free token) | live |
| Country | FATF lists, offshore-layering list (`config/jurisdictions.json`, dated) | local |
| Manual | INTERPOL red notices, official OFAC/EU/UK/UN search, FATF, Uzbek registries | links in each report |

**Not included:** any source claiming to identify intelligence officers or agents. No public screening data like that exists, and exposing such people is illegal in several countries. CIA material is used only for country background.

## How to read a result

- **Score 0–100** = name similarity, adjusted for birth year, country and person/company type. Each hit says why it matched.
- A hit is a **lead**. Confirm, reject (false positive) or escalate it with a written reason. The reason goes into the audit trail and the dossier.
- **INCOMPLETE** = a core source (local lists or ICIJ) could not be read. That is not a clearance.
- **blocked** = the site refused automated access (often FBI). Check it by hand with the link in **Manual checks**.
- ICIJ: appearing in the leaks is not evidence of wrongdoing.

## Ownership (UBO)

Open a case, then **Ownership →**. Enter each link (owner, % held, owned company). The calculator:
- multiplies shares along each chain and adds parallel chains;
- treats >50% at every level as control, whatever the multiplied %;
- flags circular ownership, shares over 100%, unknown %, nominee/trust wording, chains ending at a company, and no person at the threshold (default 25%, editable).

GLEIF parents are suggested automatically for companies. GLEIF shows accounting parents, not people.

## Data, privacy, licences

- Everything stays in `data/` on this computer: list index, cases, decisions, audit trail. The server listens on 127.0.0.1 only.
- Audit trail: each row is hash-chained to the previous one. The Audit tab checks the chain. To make it truly immutable, copy the log to storage you cannot rewrite.
- **OpenSanctions data is CC BY-NC 4.0, free for non-commercial use only.** Client work needs a licence from opensanctions.org. Without one, run `python3 scripts/sync_datasets.py --official-only` (OFAC + EU) and delete `data/raw/os_*.csv`.
- Optional keys go in `.env` (copy `.env.example`).
- Update `config/jurisdictions.json` after each FATF plenary (February, June, October).
