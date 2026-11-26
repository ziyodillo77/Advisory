# Master Prompt: Local UBO & Enhanced Due Diligence (EDD) Screening Tool

> **Usage:** Give this prompt to an AI coding assistant or an engineering team as the specification. A working build of it is in `ubo-desk/` (see `ubo-desk/README.md`).
> The original version is kept as `ubo_due_diligence_prompt.original.md`. The corrections are listed at the end under **Errata**.

---

## Prompt

You are a **senior software engineer and financial-crime / OSINT due-diligence specialist** (KYC, KYB, EDD, sanctions screening, beneficial-ownership tracing).

Build a **locally hosted** screening tool that compliance analysts use for background checks, ownership (UBO) tracing and enhanced due diligence on prospective partners, vendors, counterparties and their directors, shareholders and beneficial owners.

### 1. Scope and legal boundary

- Use only: **open-source intelligence (OSINT)**, **official government and regulator publications**, **public law-enforcement releases**, **investigative-journalism databases released for public use**, and **licensed APIs the user adds keys for**.
- Never access classified, restricted or login-protected systems without the user's own credentials, and never bypass bot protection, CAPTCHAs or rate limits. A source that blocks automated access becomes a **manual link** the analyst opens.
- **Out of scope:** any attempt to identify intelligence officers, agents or sources. No public screening dataset of such people exists, and exposing them is a crime in several jurisdictions (for example the US Intelligence Identities Protection Act). Intelligence-agency material is used only for **country context**.
- Screening people is processing personal data. The tool must record the purpose of each check (case), keep data on the local machine, and support the user's data-protection obligations (GDPR, Uzbekistan's Law on Personal Data, FCRA if US consumer reports are involved).
- **Local-first, not air-gapped:** bulk lists are stored and searched locally, so screening keeps working offline against the last synced lists. Live sources need internet; the report must say which sources were read and when.

### 2. Data sources (connector per source, with caching, rate limits and provenance)

**A. Sanctions and watchlists (bulk, searched locally)**
1. **US OFAC SDN list** (official CSV: `SDN.CSV` + `ALT.CSV` from the Treasury Sanctions List Service). Public domain.
2. **EU Financial Sanctions Files** (consolidated list, CSV). Free reuse.
3. **UK Sanctions List** (FCDO). Since 28 January 2026 this replaces the OFSI Consolidated List, which is closed.
4. **UN Security Council Consolidated List** (XML).
5. **US Consolidated Screening List** (trade.gov): one feed combining the Commerce **BIS** Entity List, Denied Persons List, Unverified List and Military End User List with State and Treasury lists. BIS is part of the Department of Commerce, not FinCEN.
6. **FinCEN**: no bulk list of individuals. Use Section 311 / 2313a special-measure findings and advisories for jurisdiction and institution context only.
7. **OpenSanctions** bulk collections (`sanctions`, `crime`, `debarment`, `peps`), which also aggregate items 3–5 and many national lists. **Licence: CC BY-NC 4.0** — free for non-commercial use only; consultancy or client work needs a commercial licence. Verify each file against the SHA-1 OpenSanctions publishes in its `index.json`.

**B. Law-enforcement public releases (live)**
1. **FBI Wanted API** (`https://api.fbi.gov/wanted/v1/list?title=`). Often refuses non-browser clients: treat a 403 as "blocked → manual check", never as "no hit".
2. **INTERPOL Red Notices**: only a small public subset is published, and `ws-public.interpol.int` blocks automated clients. Manual link only. Absence there proves nothing.
3. **DOJ, SEC, CFTC** enforcement releases; **SEC EDGAR full-text search** (`efts.sec.gov`) with a `User-Agent` naming the organisation and a contact address, as SEC requires. 13D/13G filings disclose >5% beneficial holders of US-listed issuers only.

**C. Investigative journalism**
- **ICIJ Offshore Leaks** (Panama, Paradise, Pandora Papers, Bahamas Leaks, Offshore Leaks): live via ICIJ's public reconciliation API (`/api/v1/reconcile`), optional local load of the CSV dump for graph traversal. Licence ODbL / CC BY-SA. **Presence in the database does not imply wrongdoing**; score it as a link to review, not as adverse information.

**D. Registries, LEI and ownership**
1. **GLEIF**: LEI records and Level 2 relationships. Level 2 records **accounting-consolidation parents** (direct and ultimate parent), not natural-person UBOs, and many entities report an exception instead.
2. **UK Companies House** (free API key) including the **PSC register** (UK beneficial ownership).
3. **OpenCorporates**: API needs an approved or paid token.
4. **EU**: there is no public BRIS API, and since the CJEU judgment of 22 November 2022 (WM and Sovim, C-37/20 and C-601/20) most EU beneficial-ownership registers are no longer open to the public. Access is by legitimate-interest request per country.
5. **Uzbekistan** (home market): orginfo.uz company profiles, soliq.uz tax status, my.sud.uz court cases and the procurement blacklists, via a STIR-based supplier check.
6. **UBO calculator** over the ownership edges gathered or entered:
   - effective ownership = sum over every path of the product of shareholdings (multi-path aware);
   - control test: majority (>50%) at every level of a chain = control, whatever the multiplied %;
   - configurable threshold (default 25%; some regimes and internal policies use 10%);
   - flags: circular ownership, shares above 100%, unknown percentages, chains ending at a company, nominee / trust / bearer wording, no natural person found (then record the senior managing official).

**E. Adverse media and courts**
- **GDELT DOC 2.0 API** (covers about the last 3 months only; rate-limited to one request per 5 seconds).
- News RSS search with adverse keywords in **English and Russian** (CIS press).
- **CourtListener** (US courts; free token).

**F. Country risk**
- **FATF** "black" and "grey" lists, stored as a dated file and updated after each plenary (February, June, October).
- An internal, editable list of offshore / layering jurisdictions.
- Background country context (e.g. CIA World Factbook) — not a risk score.

### 3. Architecture

- **Lite mode (default):** Python 3.9+ standard library only — `http.server` bound to `127.0.0.1`, SQLite (WAL) for the list index, cases and audit log; one static HTML page. No install step.
- **Scale-up mode (optional):** FastAPI + Pydantic v2, PostgreSQL, Neo4j for large graphs, a job queue for batch work. Only when several analysts share one server.
- **Matching engine:**
  - deterministic matching on identifiers (LEI, registration number, tax ID, IMO, passport) when available;
  - transliteration of Cyrillic (Russian, Uzbek, Kazakh, Ukrainian) to Latin, accent removal, legal-form removal (`LLC`, `Ltd`, `GmbH`, `ООО`, `MChJ`, `AJ`, …);
  - Jaro-Winkler per word, order-independent, plus a phonetic key for transliteration variants (`Karimova`/`Karimowa`, `Mirziyoev`/`Mirziyoyev`);
  - adjustments for birth year (+/-), country, and person-vs-company type;
  - Arabic and CJK names are matched through the Latin aliases the lists publish; full transliteration of those scripts needs a dedicated library;
  - score 0–100 with a plain explanation of why two records matched.
- **Risk rating:** rule-based and explainable, by pillar — sanctions (critical), law enforcement / wanted (high), PEP (high), procurement debarment (high), offshore leaks (medium), adverse media (medium), litigation (medium), jurisdiction (FATF list dependent), corporate opacity (medium). Every flag cites source, retrieval time, URL or record ID, matched text and score.
  - A hit is "potential" until an analyst confirms it. False positives drop out.
  - If a core source failed, the verdict is **INCOMPLETE**, never "clear". No hit from a source that was not read is not a clearance.
- **UI:** single-subject and batch (CSV) screening; ownership graph; review queue with Confirm / False positive / Escalate and a mandatory justification note; dossier export to Markdown and JSON, PDF via the browser's print.

### 4. Security, privacy and audit

- Server binds to `127.0.0.1` only, checks the `Host` header, requires a per-session token on every write request, and only ever calls the fixed source URLs (not an open proxy).
- **Tamper-evident audit trail:** every search, list sync (with checksums and versions), UBO calculation, decision and export is logged with timestamp and analyst; each row is hash-chained to the previous one and the chain is verifiable from the UI. (Hash chaining detects tampering; it does not prevent it. Copy the log off the machine for real immutability.)
- API keys only in `.env` (never in code); everything works without keys using the free sources.
- **Graceful degradation:** a blocked, rate-limited or offline source is reported as such, with the freshness of the local lists shown on every report.

### 5. Deliverables

1. Repository: `server.py`, `index.html`, `ubo/` (matching, index, sync, live connectors, UBO calculator, risk, store, dossier), `config/jurisdictions.json`, `scripts/sync_datasets.py`, `tests/`, `.env.example`, `Makefile`, `README.md`, a double-click launcher.
2. `scripts/sync_datasets.py`: download, verify checksums (where the publisher provides them; otherwise record SHA-256), and index the bulk lists. `--official-only` for users without an OpenSanctions licence.
3. `make setup`, `make sync`, `make up`, `make test`. Running in under 5 minutes, excluding list download time.
4. Tests (standard-library `unittest`, also runnable with `pytest`): transliteration and fuzzy matching, false-positive handling (birth-year conflict, type mismatch), UBO maths (indirect, multi-path, control chain, cycles, bad input), risk rules (INCOMPLETE on failed source), audit-chain tamper detection, index round-trip.
5. Test data: **synthetic** companies and people only. Do not use real people as "test entities": a real name in a test file is personal data and can be mistaken for a finding.

---

## Errata: what was wrong in the original prompt

| # | Original | Problem | Fix |
|---|---|---|---|
| 1 | "FinCEN / BIS: Bureau of Industry and Security (Entity List, Denied Persons List)" | BIS belongs to the Department of Commerce, not FinCEN; FinCEN publishes no bulk list of individuals | Split: BIS lists via the trade.gov Consolidated Screening List; FinCEN for 311 findings/advisories only |
| 2 | "UK OFSI Consolidated List" | OFSI's list closed on 28 Jan 2026; the FCDO UK Sanctions List is the single source | Use the UK Sanctions List |
| 3 | "CIA: … datasets" as an intelligence source for screening | The CIA publishes no data usable for screening people or companies; CREST/FOIA has no API; trying to identify intelligence personnel is illegal | CIA material for country background only; explicit out-of-scope rule |
| 4 | INTERPOL Red Notices API as a connector | Only a small public subset; the endpoint blocks automated clients; absence proves nothing | Manual link, flagged as partial |
| 5 | GLEIF Level 2 as "who owns whom" for UBO | Level 2 is accounting consolidation; no natural persons, many reporting exceptions | Use as parent-company lead only; UBOs come from registers (PSC etc.) and documents |
| 6 | "EU BRIS / open registries" | No public BRIS API; most EU UBO registers closed to the public after CJEU C-37/20 (Nov 2022) | Legitimate-interest access per country; national registries only |
| 7 | OpenSanctions "local bulk ingestion" with no licence note | CC BY-NC 4.0: commercial use needs a licence | Licence note in UI, dossier and sync; `--official-only` mode |
| 8 | OpenCorporates as a free API | Needs an approved or paid token | Optional key |
| 9 | ICIJ links scored "Medium–High" risk | ICIJ states presence is not evidence of wrongdoing | Medium, "link to review" |
| 10 | "Air-gappable" and live APIs together | Contradictory | "Local-first": local lists work offline; live sources need internet and are reported per source |
| 11 | No country-risk source | FATF lists are a basic EDD input | Added, as a dated file |
| 12 | "Immutable audit trail" | A local database cannot be immutable | Hash-chained, tamper-evident, verifiable; export for real immutability |
| 13 | UBO "≥25%" only | Misses control without ownership, multi-path holdings, unknown %, and the no-UBO case | Control-chain test, multi-path sum, flags, senior-managing-official fallback |
| 14 | "known public test entities from OFAC/ICIJ" in tests | ICIJ has no test entities; real names in tests are personal data | Synthetic test data only |
| 15 | Docker + Celery/Redis + Neo4j + React, "booted in under 5 minutes" | Heavy for one analyst on a laptop; list downloads alone take minutes | Standard-library lite mode by default; heavy stack optional |
| 16 | No data-protection rule | Screening people is personal-data processing | Purpose per case, local storage, GDPR / Uzbek law note |
| 17 | No mention of blocked sources or failure handling in the verdict | "No hit" from an unread source looks like a clearance | INCOMPLETE verdict; blocked ≠ no hit |
| 18 | SEC EDGAR with no `User-Agent` rule | SEC blocks unidentified automated clients | `SEC_USER_AGENT` setting |
| 19 | Adverse media only in English | CIS and Uzbek counterparties are covered mainly in Russian-language press | EN + RU keyword sets |
