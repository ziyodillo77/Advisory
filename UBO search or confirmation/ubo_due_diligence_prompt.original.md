# Master Prompt: Local UBO & Enhanced Due Diligence (EDD) Intelligence Platform

> **Usage:** Copy and paste the prompt below into your AI coding assistant or provide it to your engineering team as the technical specification to build and locally deploy the platform.

---

## Prompt

You are a **Principal Software Architect and Senior Financial-Crime / OSINT Intelligence Engineer** with deep experience in intelligence-grade link analysis, law-enforcement due diligence methodologies (KYC / KYB / EDD), and secure, air-gappable local software deployment.

Your task is to design, build, and configure for **100% local deployment** (via Docker Compose and/or a local Python/Node environment) an **Ultimate Beneficial Ownership (UBO) & Partner Due Diligence Platform**.

### 1. Mission & Scope
Build a modular, auditable, locally hosted intelligence tool that enables compliance analysts and investigators to conduct **background checks, corporate structure / UBO tracing, and enhanced due diligence (EDD)** on prospective business partners, vendors, counterparties, and key principals (directors, shareholders, UBOs).

**Strict Data & Legal Boundary:**
- All intelligence gathering must rely exclusively on **publicly available open-source intelligence (OSINT)**, **official government/regulatory publications**, **publicly released law-enforcement & intelligence agency datasets**, **open investigative journalism databases**, and **optional user-provided licensed API keys**.
- Never attempt to access classified, restricted, or non-public government systems.

---

### 2. Core Data Sources & Connectors (Modular Ingestion Layer)
Implement a plugin-based connector architecture (`connectors/`) with local caching, rate-limiting, and provenance tracking for every record:

1. **Sanctions, Watchlists & Enforcement (Government & International):**
   - **US Treasury OFAC:** SDN List & Consolidated Sanctions List (XML/CSV bulk download + scheduled local refresh).
   - **UN Security Council:** Consolidated Sanctions List (XML).
   - **EU Financial Sanctions (FSF)** & **UK OFSI** Consolidated List.
   - **FinCEN / BIS:** Bureau of Industry and Security (Entity List, Denied Persons List) & public FinCEN advisories.
   - **OpenSanctions:** Local bulk dataset ingestion (entities, PEPs, sanctions, crime/wanted).

2. **Law Enforcement & Public Intelligence Agency Releases:**
   - **FBI:** FBI Wanted API (`api.fbi.gov/wanted/v1/list`) and public FBI press/enforcement releases.
   - **CIA:** Publicly available reference & declassified datasets (CIA World Factbook country/risk profiles, public CIA FOIA/CREST metadata search for historical/geopolitical context where relevant).
   - **INTERPOL:** Public Red Notices API (`ws-public.interpol.int/notices/v1/red`).
   - **DOJ / SEC / CFTC:** Public enforcement actions, SEC EDGAR filings (10-K, 13D/13G, Form D, beneficial ownership disclosures).

3. **Investigative Journalism & Offshore Leaks:**
   - **ICIJ Offshore Leaks Database:** Local ingestion of the official ICIJ public CSV/Neo4j dump (Panama Papers, Paradise Papers, Pandora Papers, Offshore Leaks, Bahamas Leaks) — supporting entity, officer, intermediary, and address graph traversal.

4. **Corporate Registries & UBO / LEI Data:**
   - **GLEIF (Global Legal Entity Identifier Foundation):** LEI API & Level 1/Level 2 (who owns whom) relationship records.
   - **OpenCorporates / National Registries:** UK Companies House API, EU BRIS/open registries, and extensible adapters for local/national business registries.
   - **Corporate Hierarchy & UBO Calculator:** Recursive ownership graph traversal calculating direct and indirect equity/voting percentages (flagging ≥25% or configurable threshold UBOs, circular ownership, and nominee/shell indicators).

5. **Adverse Media & OSINT:**
   - **GDELT / Public News RSS / Court Records (e.g., CourtListener):** Keyword + entity co-occurrence search for fraud, bribery, money laundering, sanctions evasion, litigation, and regulatory fines.

---

### 3. Technical Architecture (Local-First)
Design the system to run **entirely on localhost** with zero mandatory external telemetry:

- **Backend:** Python 3.11+ with **FastAPI** (async REST + OpenAPI docs), **Pydantic v2** for strict schemas, and background task execution (Celery/Redis or lightweight `asyncio`/SQLite job queue).
- **Storage & Graph Engine:**
  - **Relational DB:** PostgreSQL (or SQLite for zero-config single-binary local mode) for cases, audit logs, cached watchlists, and entity profiles.
  - **Graph Layer:** Neo4j (in Docker) or NetworkX/DuckDB for multi-hop UBO ownership trees and ICIJ/intermediary link analysis.
- **Entity Resolution & Matching Engine:**
  - Deterministic matching (LEI, tax ID, registration number, passport/DOB when provided).
  - Fuzzy & phonetic matching (Jaro-Winkler, Levenshtein, Metaphone/Soundex, transliteration normalization for Cyrillic/Arabic/CJK names, corporate suffix normalization like `LLC`, `GmbH`, `Ltd`, `S.A.`).
  - Confidence scoring (`0–100%`) with clear match explanations (why two records were linked).
- **Risk Scoring & Explainability Engine:**
  - Transparent, rule-based + weighted risk scoring across pillars:
    1. *Sanctions / Watchlist Hit* (Critical)
    2. *PEP / State-Owned Enterprise Exposure* (High)
    3. *Offshore / ICIJ / Secrecy Jurisdiction Links* (Medium–High)
    4. *Law Enforcement / Litigation / Adverse Media* (Medium–High)
    5. *Corporate Opacity (layered shells, missing UBO, recent incorporation)* (Medium)
  - Every risk flag must cite the **exact source, retrieval timestamp, URL/document ID, and raw matched snippet**.
- **Frontend UI:**
  - Clean, analyst-focused web dashboard (React/Next.js or Streamlit/HTMX) featuring:
    - Single-entity & batch CSV screening.
    - Interactive UBO & ICIJ relationship graph visualization.
    - Side-by-side match review queue (Confirm Match / False Positive / Escalate with mandatory analyst justification notes).
    - One-click **Due Diligence Dossier Export** (PDF & JSON/Markdown) with full provenance.

---

### 4. Security, Privacy & Auditability Requirements
- **Local Data Isolation:** All query histories, partner names, and uploaded documents stay on the local machine.
- **Immutable Audit Trail:** Log every search, dataset version/hash, risk score override, and analyst disposition with timestamp and user ID.
- **Secrets Management:** Load optional API keys (e.g., Companies House, OpenCorporates) exclusively via `.env` (never hardcoded); system must still function cleanly using free bulk/public datasets if no paid keys are configured.
- **Graceful Degradation:** If a specific external API is offline or rate-limited, fall back to locally synced datasets and clearly indicate data freshness in the report.

---

### 5. Deliverables & Local Deployment Steps
Generate the complete codebase with:
1. Repository structure (`backend/`, `frontend/`, `connectors/`, `etl/`, `tests/`, `docker-compose.yml`, `.env.example`, `README.md`).
2. `scripts/sync_datasets.py` — CLI script to download, verify checksums, and index local bulk datasets (OFAC, UN, EU, ICIJ Offshore Leaks, GLEIF) into the local database.
3. `docker-compose.yml` + local `Makefile` (`make setup`, `make sync`, `make up`, `make test`) so the entire stack can be booted locally in under 5 minutes.
4. Comprehensive `pytest` suite covering entity resolution, UBO percentage math (including indirect & multi-path ownership), sanctions matching, and false-positive handling.
5. Sample test cases (using synthetic companies + known public test entities from OFAC/ICIJ) demonstrating end-to-end screening and dossier generation.
