# Career Platform V2 — Unified Career OS, Role Templates, AI Fellowships & JIT 08:00 WAT Design

**Date:** 2026-12-09  
**Owner:** John Victor Aniekwe (`Nice-Major/Nice-Major`, `https://nice-major.github.io/Nice-Major/`)  
**Status:** Ready for User Approval (Independent Builder Check Passed & Resolved)

---

## 1. Intent & Why

Turn `Nice-Major/Nice-Major` into a single, disciplined, zero-drift **Career & Fellowship Operating System** that represents John Victor Aniekwe at executive quality across every aligned engineering and AI Fellowship track.

Empirical audit of live production runs (`2026-11-28` → `2026-12-08`), prior art (3 public Gemini conversations, public GitHub repos `NovaPay` and `sre-assessment`), and `index.html` exposed seven concrete pipeline defects, severe score compression (`96.9%–98.5%`), missing downloadable CVs on the portfolio, an 8–13+ hour GitHub Actions `on: schedule` queue delay missing the `08:00 AM WAT` SLA, and time-sensitive AI Fellowship openings (**Mozilla Foundation Dec 17, 2026** and **OpenAI Foundation Jan 6, 2027**) currently unserved by the commercial job pipeline.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals (G1–G8)
- **G1 — Deterministic `Learn → Guard → Review → Score` Loop:** One declarative contract (`config/goal_contract.json`) and unified control loop (`scheduler/control_loop.py`) evaluating every CI change and every live run against fixed, non-inflated gates; durable state persistence across runs; zero dry-run pollution.
- **G2 — Exhaustive, High-Precision Job Search, Filtering & Ranking:** Fix false geo-rejections (`remote-first`, `Remote - UTC+1`), filter out inactive/404 links before scoring, expand zero-cost discovery (RemoteOK 4 MB fix, Himalayas, Working Nomads, Jobicy multi-tag, Arbeitnow pages 1–3, EMEA ATS seeds), tighten compound tech title matching, and widen score spread from `1.6 pts` to `~20–35 pts` (`62–96%`).
- **G3 — Researched Role Base Templates & Grounded Tailoring:** Store version-controlled, 2025–2026 researched base templates under `data/templates/roles/` (8 role tracks + 1 comprehensive `master_cv`), upgrade the Fact Judge with a verified Technology & Certification Allowlist, and eliminate awkward deterministic text stitching.
- **G4 — Prior-Art Integration & Cross-Platform Cleanup:** Incorporate verified public proof repos (`Nice-Major/NovaPay`, `Nice-Major/sre-assessment`) into SSOT/portfolio; retire legacy Google Apps Script `Code.gs` and stale local artifacts with outdated phone/dates; keep Stepcon `HardwareEngine.gs` decoupled in Google Workspace; reject unverified numbers from Gemini #3's Talan draft.
- **G5 — Executive Portfolio + Clean Downloadable Master CV:** Supersede the private Google Site by upgrading `index.html` (`https://nice-major.github.io/Nice-Major/`) into an executive web showcase visually distinct from the printed CV. Clicking **Download Resume** downloads a crisp, ATS-ready comprehensive **Master CV** (`.pdf` + `.docx`) alongside role-specific CVs pre-built under `assets/cv/` with clean `9.5–10pt` A4 typography, zero `.docx` `mailto:` duplication, and zero double `---` rules.
- **G6 — Guaranteed Just-In-Time `08:00 AM WAT` Mail Arrival:** Bypass GitHub Actions' 8–13h `on: schedule` queue via a zero-cost **Cloudflare Workers Cron Trigger** (`07:48` + `07:55 WAT` → GitHub `workflow_dispatch`), backed by WAT-date idempotency and durable `state` branch persistence, with `cron-job.org` documented as a 3-minute zero-CLI Day-1 bridge.
- **G7 — Administrator Clarity & Operational Craft:** Single `python cli/main.py status` & `python cli/main.py check --mode ci` command surface, unified daily control report + `GITHUB_STEP_SUMMARY` showing exact Implemented/Partial/Pending status per goal, standardized directory layout, clean filenames, and verified typography.
- **G8 — Dedicated AI Fellowship Discovery & Tailoring Stream:** First-class `fellowship` pipeline (`data/fellowship-sources.json`) combining structured feeds (Workday CXS JSON for Gates Foundation, ReliefWeb API v2, filtered Opportunities for Africans / UN Talent RSS, AI-for-good ATS boards) and a verified cohort watchlist with deadline alerts (30/14/7 days), Nigeria/Africa eligibility gating (filtering out US/UK/Canada visa traps), dedicated `ai_fellow` Statement of Purpose packets, and immediate ready-to-submit packets for **Mozilla Foundation (Dec 17, 2026)** and **OpenAI Foundation (Jan 6, 2027)**.

### Non-Goals
- Deploying paid APIs, external databases, Node/Astro build toolchains, or Reactive Resume v5.
- Touching or migrating Stepcon's separate `HardwareEngine.gs` ERP in Google Workspace.
- Automatically mutating candidate facts in `data/profile-data.json` via learning loops.
- Solving logins/CAPTCHAs or scraping fragile auth-gated HTML portals.

### Anti-Goals (Failure Conditions Even If Code Runs)
- **Hallucinated credentials, tools, dates, or KPIs** (e.g., inventing `99.95%`, GCP production ownership, or active CyberOps certification).
- **Duplicate daily emails** triggered by backup crons or GitHub Actions cache eviction.
- **Regressing existing test suites** (all 634 existing unit/integration/E2E tests must remain green or be intentionally updated with explicit contract justification).
- **Printing a webpage screenshot as a resume** instead of delivering a true ATS-compliant PDF/DOCX document.

---

## 3. Immutable Constraints & Verified Candidate SSOT

- **Single Source of Truth:** `data/profile-data.json`
- **Canonical Contact:** John Victor Aniekwe · Lagos State, Nigeria (WAT, UTC+1) · `+2348130004114` · `aniekwevictor9@gmail.com` · `https://nice-major.github.io/Nice-Major/` · `https://github.com/Nice-Major` · `https://www.linkedin.com/in/victor-aniekwe`
- **Verified Employment Dates (User-Confirmed):**
  - GVOC — DevOps Engineer / Platform Architect (`December 8, 2025 – Present`, UK remote)
  - TeKnowledge — Cloud Engineer, Azure App Service (Dev & OSS) (`October 2021 – July 31, 2026`, 8-month concurrent overlap confirmed accurate)
  - Access Bank Plc (`January 2021 – September 2021`)
  - State Ministry of Finance, Budget & National Planning (`March 2019 – March 2020`)
  - Nigerian Airspace Management Agency (NAMA) (`July 2016 – December 2016`)
- **Verified KPIs (exact 4):** `99.9%` enterprise Azure uptime; `99%` L3 first-day resolution; `>60%` Growth Intelligence AI prediction success rate; `Under 15 minutes` multi-env IaC provisioning.
- **Verified Public Engineering Proof Repos (to add to `profile-data.json` `projects`):**
  - `Nice-Major/NovaPay` (AWS SAM, Lambda, API Gateway, DynamoDB PITR, Secrets Manager, GitHub OIDC, rootless Docker, 8-gate DevSecOps CI/CD, Prometheus, STRIDE)
  - `Nice-Major/sre-assessment` (Elastic Stack, OpenTelemetry, Online Boutique Observability on AKS)
- **Certifications Hygiene:** Active: KCNA (2025–2027), AWS SAA (2024–2027), AWS DVA (2024–2027). Training: KCNE (Jun 2025). Expired: AWS CCP (2022–2025 — display tense `"Expired"`, de-emphasized on portfolio/CVs). Pursuing: Cisco CyberOps Associate (`CBROPS 200-201`) — move unverified syllabus topics (`Wireshark`, `tcpdump`, `NetFlow`, `EDR`, `MITRE ATT&CK`, `SIEM`) out of verified core skills into a clearly labeled `"Currently Pursuing"` block so interviews remain 100% defensible.
- **Runtime Stack:** Python 3.11+ stdlib (`urllib`, `json`, `xml.etree.ElementTree`, `concurrent.futures`, `zipfile`) for zero-cost CI execution; zero-build static HTML/CSS/JS for GitHub Pages (`index.html`).

---

## 4. Approaches Considered & Decision

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **A — Unified Single-Repo Career OS + Cloudflare JIT Cron** | Single zero-dependency Python + GitHub Pages repo (`Nice-Major/Nice-Major`), 8 role templates + Master CV, dedicated AI Fellowship stream, Cloudflare Worker JIT cron (`07:48` + `07:55 WAT`), orphan `state` branch. | \$0/mo, single SSOT, zero infra sprawl. Requires one ~5-min user step for Fine-Grained PAT + CF Worker (or `cron-job.org`) + deleting legacy `Code.gs`. | Architecture selected |
| **B — Astro/Vite Portfolio + `cron-job.org` Only** | Adds Node/Astro static site build and relies only on volunteer-run `cron-job.org`. | Introduces Node build/dependency overhead; no encrypted secret store or SLA on cron. | Rejected |
| **C — Approach A Executed Urgent-First (Wave 1 → Wave 2)** | Identical architecture to Approach A, sequenced so Wave 1 ships the 7 critical pipeline/filter/scoring fixes, `Learn → Guard → Review → Score`, and AI Fellowship stream (protecting **Mozilla Dec 17** & **OpenAI Jan 6** deadlines) before Wave 2 ships role templates, executive portfolio + Master CV, Cloudflare cron, and cleanup. | Same clean end-state as A, while eliminating urgent fellowship deadline risk immediately. | **SELECTED (User Approved)** |

---

## 5. Detailed Architecture by Wave

### Wave 1 — Deterministic Control Loop, Search/Scoring Fixes & AI Fellowship Stream

#### 1.1 Declarative Goal Contract & `Learn → Guard → Review → Score` (`G1`, `G7`)
- **New `config/goal_contract.json`:** Single machine-readable source defining `G1`..`G8`, each with `id`, `title`, `status` (`implemented` | `partial` | `pending`), `owner_modules`, `invariants`, and `thresholds`.
- **New `scheduler/control_loop.py`:** Unifies `workflow_optimizer.py` and `self_learning.py` into a 4-stage deterministic gate:
  - **LEARN (`scheduler/self_learning.py`):** Separate `live_runs` and `dry_runs` arrays in `output/state/learning_state.json`. Only `live_runs` update UCB1 ATS bandit budgets, `skill_gap_days`, and `adaptive_policy`. Remove `'sequential'` fallback in `.github/workflows/daily_dispatch.yml` (`ATS_ROTATION_MODE: ${{ github.event.inputs.ats_rotation_mode || vars.ATS_ROTATION_MODE || '' }}`) so dry-spell `random` switching activates in CI.
  - **GUARD:**
    - `cli/main.py check --mode ci`: Runs deterministic contract checks (validates `data/profile-data.json`, checks `ROLE_TAXONOMY` ↔ `targetTitles` parity, validates every `data/templates/roles/*.json` against SSOT allowlists, scans generated docs for forbidden Credly links, `mailto:` leaks, ligatures, and placeholder markers).
    - Pre-dispatch runtime guard in `scheduler/daily_dispatch.py`: enforces `opp.is_active == True`, attachment size `< 10 MB`, `%PDF` / `PK` magic bytes on PDF/DOCX, and WAT-date idempotency (`compute_wat_delivery_metrics()["wat_date"]`) before SMTP send.
    - Hardened `tailoring/llm_tailor.py` Fact Judge v2: adds a dynamic **Verified Technology & Certification Allowlist** derived from `profile-data.json` so LLM polishing rejects fabricated tools (e.g., GCP/ArgoCD/Splunk/SOC 2) or unheld certs (e.g., CKA/AZ-104).
  - **REVIEW:** Writes one unified daily control report (`output/workflow_reviews/daily_control_report_{date}.md`) and `output/state/admin_status.json`, mirrored to `$GITHUB_STEP_SUMMARY` and inspectable via `python cli/main.py status [--json]`.
  - **SCORE:** Non-inflated 0–100 rubric: `dry_run` runs tagged `[DRY-RUN]` and excluded from live 7-day trends & SLA scores; deterministic-only tailoring capped at `20/25` (`25/25` requires `llm_succeeded > 0`); score differentiation graded via spread (`>= 12 pts` across `>= 5` jobs).
- **Durable State Persistence (`.github/workflows/daily_dispatch.yml`):** Add orphan `state` git branch sync (checkout `state` into `output/state/` at job start, commit & push updated `dispatch_log.json`, `opportunity_history.json`, `learning_state.json`, `ats_board_registry.json`, `role_feedback.json` at job end with `permissions: contents: write`), keeping `actions/cache@v4` only as fallback.

#### 1.2 Exhaustive Job Search, Geo-Filtering & De-Compressed Scoring (`G2`)
- **`discovery/filters.py`:**
  - Fix line 210 (`INCOMPATIBLE_REMOTE_REGION_PATTERNS`): replace wildcard negative lookahead with an explicit list of incompatible countries/regions (`US`, `USA`, `Canada`, `North America`, `AMER`, `Americas`, `LATAM`, `APAC`, `Australia`, `India`, `UK only`, `EU only`, etc.) AND allow positive multi-region overrides (`"Remote - Americas, EMEA, APAC"` → admitted!).
  - Add non-US geo locks (`uk only`, `right to work in the uk`, `eu residents only`, `latam only`, `india only`) when no visa sponsorship or Nigeria/EMEA/Global match is present.
  - Expand positive remote/timezone signals (`nigeria`, `lagos`, `west africa`, `sub-saharan africa`, `utc+1`, `utc+0`, `gmt`, `wat`, `cest`, `european business hours`, `anywhere in the world`, `location independent`, `globally distributed`).
  - Expand visa sponsorship cues (`eu blue card`, `global talent visa`, `tier 2`, `certificate of sponsorship`, `immigration sponsorship`, `visa & relocation`), scope `NO_SPONSORSHIP_PATTERNS` to sentence level, and include `title` in `visa_ok`.
- **`discovery/verifier.py` + `scheduler/daily_dispatch.py`:**
  - Filter out `opp.is_active == False` before scoring/tailoring.
  - Wire `is_fresh_date(..., reference_date=datetime.now(timezone.utc), max_age_days=45)` cleanly when `posted_date` is present (skipping freshness drop when `posted_date` is blank).
- **`discovery/sources.py`, `discovery/ats_providers.py`, `discovery/board_registry.py`, `data/company-boards.json`:**
  - Fix `RemoteOKAdapter` max response bytes (`512 KB` → `4 MB`), increase non-ATS timeouts (`5s` → `10s`), run non-ATS adapters concurrently in `ThreadPoolExecutor`.
  - Add multi-tag `JobicyAdapter` queries (`devops`, `cloud`, `sysadmin`), paginate `ArbeitnowAdapter` (pages 1–3), and add zero-cost **Himalayas** (`https://himalayas.app/jobs/api`) and **Working Nomads** JSON adapters.
  - Tighten `ats_providers.py:filter_role_matches()` so bare words (`support`, `system`, `platform`, `administrator`, `specialist`) require tech qualifiers (`cloud|technical|l3|it|devops|linux|ai|data|infrastructure|kubernetes|production`) — eliminating Sales/HR/Office noise.
  - Seed `data/company-boards.json` across all 6 ATS providers with EMEA/Africa/Global-remote tech employers, and add 21-day geo-yield backoff in `board_registry.py` for boards yielding 0 eligible across 3 scans.
- **`engine/competency.py` & `engine/scorer.py`:**
  - Add deterministic compound token-rule title matcher supporting inverted/composite titles (`AWS Cloud Engineer`, `Kubernetes Engineer`, `MLOps Engineer`, `AI Infrastructure Engineer`, `Production Engineer`, `AI Fellow`) while keeping explicit non-tech guard (`Sales`, `Marketing`, `HR`, `Recruiting`, `Copywriter` → `0.0`).
  - Expand `CANONICAL_TECH_MAP` (+70 real market tools like `Java`, `Go`, `Kafka`, `Datadog`, `Splunk`, `ArgoCD`, `OpenShift`, `Pulumi`, `Vault`, `PostgreSQL`, `PyTorch`, `LangChain`, `vLLM`) so real skill gaps surface accurately.
  - De-compress scoring (preserving all 5 weights summing to `1.0` and keeping synthetic benchmarks `>= 75%`):
    - **Skills (35%):** Remove blanket `+10.0` bonus; blend weighted coverage (70%) + matched evidence depth (30%).
    - **Title (25%):** Graded tiers: exact target + right seniority (`100`), composite/adjacent (`85`), seniority mismatch (`72`), unrelated (`0` → overall `0.0`).
    - **Metrics (15%):** Fix word boundaries (`\bha\b`, `\bai\b`, `\bml\b`); baseline `50` + 5 verified KPI pillars (`+15` Uptime/SLA, `+12` L3/RCA, `+10` IaC/CI-CD, `+8` AI/ML, `+5` FinOps/SecOps).
    - **Mobility (15%):** Explicit Nigeria/Africa/EMEA/Worldwide/UTC+1 (`100`), Visa Sponsorship (`95`), generic `"Remote"` (`86`), neutral (`60`), disqualified (`0`).
    - **Certs (10%):** No-cert baseline `72`, adjacent cert `65`, direct match `100`.

#### 1.3 First-Class AI Fellowship Stream (`G8`)
- **New `data/fellowship-sources.json`:** Two-tier zero-hallucination registry:
  - *Tier A (Automated Structured Feeds):*
    - **Workday CXS JSON adapter** (`discovery/fellowships.py`): `POST https://gatesfoundation.wd1.myworkdayjobs.com/wday/cxs/gatesfoundation/Gates/jobs` (extensible to other Workday foundations/NGOs).
    - **ReliefWeb API v2 adapter** (filtered for AI/Cloud/Digital + Fellow/Consultant + Nigeria/Africa/Remote).
    - **Filtered RSS feeds:** Opportunities for Africans (`https://www.opportunitiesforafricans.com/feed/`) + UN Talent RSS, filtered strictly by `(ai|llm|cloud|devops|data|technology) AND (fellow|fellowship|residency)` + non-expired deadline.
    - **Curated AI-for-good ATS boards** (Mozilla, Kairos, civic-tech orgs) with fellowship filter.
  - *Tier B (Verified Annual/Cohort Watchlist):* Canonical URL, verified open/close dates, eligibility rules, and deterministic 30/14/7-day deadline alerts + HTTP `HEAD`/title change checks for **OpenAI Foundation Fellowship** (`Jan 6, 2027`), **Mozilla Foundation Fellowship** (`Dec 17, 2026`), **Gates Foundation Africa AI Fellows**, **AU Digital & Innovation Fellowship**, **Code for Africa**, **SATAF Nigeria**, **SPAR**, **AI Safety Nigeria**, **Data.org CAN**.
- **Fellowship Eligibility Gate:** Allows `Abuja`, `Lagos`, `Nigeria`, `Sub-Saharan Africa`, `Africa Regional`, `Global Remote`, or `Visa Sponsored`; hard-rejects `US/UK/Canada work auth required without sponsorship` (e.g., Anthropic Fellows) and `PhD/Faculty required` (e.g., Schmidt Faculty Fellows).
- **Digest & Immediate Packets:** Dedicated **"AI Fellowships & Public-Interest Grants"** section at the top of the daily digest (`dispatch/digest.py`) surfacing upcoming deadlines; CLI command `python cli/main.py fellowships [--live] [--tailor <slug>]`; generate verified, submission-ready **Mozilla Foundation (Dec 17)** and **OpenAI Foundation (Jan 6)** fellowship packets immediately under `output/applications/`.

---

### Wave 2 — Role Base Templates, Executive Portfolio + Master CV, JIT 08:00 WAT Cron & Cleanup

#### 2.1 Researched Role Base Templates & Clean Document Engine (`G3`, `G5`)
- **New `data/templates/roles/`:**
  - `manifest.json` mapping all 17+ target titles + fellowship titles → template ID.
  - **9 declarative JSON templates** (all 100% SSOT-grounded):
    1. `master_cv.json` — Comprehensive generic Master CV for portfolio **"Download Resume"** (all verified roles, curated cross-domain competencies, 4 KPIs, verified projects, active certs).
    2. `devops_core.json` — DevOps / CI-CD / IaC Engineer
    3. `devsecops.json` — DevSecOps & Cloud Security Engineer
    4. `platform_sre.json` — Platform Engineer & Site Reliability Engineer (SRE)
    5. `cloud_architect.json` — Multi-Cloud Solutions Architect (AWS & Azure)
    6. `ai_cloud_architect.json` — AI Platform & Cloud Solutions Architect
    7. `cloud_infra_linux.json` — Cloud Infrastructure & Linux Systems Engineer
    8. `l3_cloud_support.json` — Senior L3 Cloud Support & Escalation Engineer
    9. `ai_fellow.json` — Applied AI & Public-Interest Cloud Fellow (includes Statement of Purpose blueprint: Applied AI Engineering → Prototyping & Evaluation → Builder/Teacher Enablement → Responsible Deployment → Mission Alignment).
  - Each template defines: `headline`, `summary` (2–3 sharp sentences, zero tack-on clauses), `skill_category_order`, `pruned_skills` (~80–120 words per role so print stays readable), `bullet_priority_order` (referencing verified SSOT bullets), `ats_keyword_bank`, `certification_priority`, and `cover_letter_blueprint` (4 crisp human-grade paragraphs eliminating verbatim raw-bullet stitching).
- **Document Typography, Bug Fixes & File Naming Standard (`tailoring/cv_tailor.py`, `letter_tailor.py`, `pdf_renderer.py`, `rebuilder.py`):**
  - Fix `pdf_renderer.py:116,214` regex so `[email](mailto:email)` renders cleanly as `email` (no `(mailto:...)` leak in `.docx` or fallback PDFs).
  - Fix double `---` rule in `cv_tailor.py:382-386`.
  - Upgrade print CSS from cramped `8.7pt / 1.28` to executive **`9.8pt / 1.42` on clean A4 (2 pages max)** with `font-variant-ligatures: none`, clean typographic dashes (`–` instead of `--`), and zero stray markdown `*italics*` in HTML.
  - **Standardized File Naming:**
    - Portfolio static downloads (`assets/cv/`): `John_Victor_Aniekwe_Master_CV.pdf` / `.docx` and `John_Victor_Aniekwe_<Role>_CV.pdf` / `.docx`.
    - Opportunity packages (`output/applications/<Company>_<Role>/` and `output/packages/<YYYY-MM-DD>/`): `John_Victor_Aniekwe_<Company>_<Role>_CV.pdf` (plus `.docx`, `.md`) and `John_Victor_Aniekwe_<Company>_<Role>_Cover_Letter.pdf` (plus `.docx`, `.md`). *(Keep existing `application_filename()` test contracts backward-compatible where tests assert exact names, or update cleanly with tests.)*

#### 2.2 Executive Portfolio Rebuild (`index.html`) & Static CV Hub (`G5`)
- Supersede the private Google Site with a completely upgraded, zero-build **`index.html`** at `https://nice-major.github.io/Nice-Major/` designed specifically for **human & recruiter web browsing** (visually distinct from the printed ATS CV):
  - **Hero + Sticky Role Switcher above the fold:** Switch across `All / Overview`, `DevSecOps & AI Platform`, `Cloud Architect`, `Cloud Infra & Linux`, `L3 Cloud Support`, and `AI Fellowship` — immediately updating Hero positioning, filtering/reordering Capabilities, and hiding any experience card with 0 matching bullets.
  - **Primary Hero CTA — "Download Resume (PDF)" + "DOCX":** Downloads the pre-built, CI-regenerated comprehensive **`assets/cv/John_Victor_Aniekwe_Master_CV.pdf`** (and `.docx`), with a secondary dropdown/strip for role-focused CV downloads (`DevSecOps`, `Cloud Architect`, `Cloud Infra`, `L3 Support`, `AI Fellow`). No more `window.print()` webpage dump as the primary resume CTA.
  - **4-Card Verified KPI Proof Strip:** `99.9%` Uptime SLA · `99%` L3 First-Day RCA · `>60%` AI Prediction Success · `<15 Min` IaC Provisioning.
  - **Featured Engineering Projects Section:** Showcases `Nice-Major/NovaPay`, `Nice-Major/sre-assessment`, and the GVOC Growth Intelligence AI Platform with live GitHub links and stack badges.
  - **Credentials with Status Pills:** Distinct `Active`, `Training`, `Currently Pursuing` badges; `"Expired"` tense fixed (expired AWS CCP hidden or tucked cleanly under an expandable archive).
  - **Stepcon Solutions (`RC - 8284984`) B2B Section:** Surfaces CAC registration, `b2bConsultancyPitch`, and `synchronousHours` cleanly.
  - **Technical Polish:** OpenGraph/Twitter meta tags, `<title>John Victor Aniekwe — Cloud, DevSecOps & AI Platform Engineer</title>`, `font-variant-ligatures: none`, clean `h1` desktop fit, inline fallback data so local `file://` preview works cleanly, and recruiter-grade footer (removing internal developer notes).
- **CI Asset Builder (`scripts/build_portfolio_cvs.py`):** Regenerates all `assets/cv/*.pdf` and `assets/cv/*.docx` deterministically from `data/profile-data.json` + `data/templates/roles/` so the portfolio CVs never go stale.

#### 2.3 Guaranteed JIT `08:00 AM WAT` Delivery (`G6`)
- **New `infra/cloudflare-cron/`:**
  - `wrangler.toml`: `crons = ["48 6 * * *", "55 6 * * *"]` (`07:48 AM WAT` primary + `07:55 AM WAT` idempotent safety retry).
  - `src/index.js`: ~45-line Cloudflare Worker calling `POST https://api.github.com/repos/Nice-Major/Nice-Major/actions/workflows/daily_dispatch.yml/dispatches` using encrypted `env.GITHUB_PAT` (Fine-Grained PAT scoped ONLY to `Nice-Major/Nice-Major` → `Actions: Read and write`), with 2x retry on 5xx/network error and optional failure webhook alert.
  - `README.md`: Exact 3-minute deployment steps (`wrangler secret put GITHUB_PAT` + `wrangler deploy`) PLUS the zero-CLI `cron-job.org` Day-1 bridge instructions and annual PAT rotation reminder.
- **Repo Hardening:**
  - Update `scheduler/daily_dispatch.py` to use **WAT date** (`UTC+1`) for `check_daily_idempotency()` and `record_dispatch()` (preserving test compatibility via optional explicit `date_str`).
  - Keep a single last-resort disaster-recovery cron (`15 7 * * *` = `08:15 WAT`) in `.github/workflows/daily_dispatch.yml` (skipped in `<10s` whenever Cloudflare/cron-job already delivered at `07:48–07:59 WAT`).
  - Fix `scripts/schedule_task.ps1` (correct workspace path and explicit `-Live` flag for optional local Windows backup).

#### 2.4 Post-Implementation Cross-Platform Cleanup (`G4`, `G7`)
- **Automated Repo Cleanup:** Remove stale local `output/tailored/` and outdated `output/gates_foundation*` directories containing the old `+234 816 484 1085` phone / `Nov 2025` dates; update stale paths in `PROJECT.md` / `README.md`.
- **External Platform Consolidation Runbook (`docs/PLATFORM_CLEANUP_RUNBOOK.md`):** Clear checklist of what lives where (`Nice-Major/Nice-Major` = canonical career OS + portfolio; `HardwareEngine.gs` = kept separate in Google Workspace for Stepcon; `Code.gs` / old Google Site / Reactive Resume = retired) with exact 1-minute manual steps for Google Apps Script trigger deletion (which requires Google account login).

---

## 6. Builder-Check Resolutions (Explicit Architectural Calls)

The following 6 design decisions were surfaced by an independent builder review and settled explicitly so implementation requires zero guesswork:

1. **Mozilla (Dec 17) & OpenAI (Jan 6) Fellowship Packet Inputs (`G8`):** *[Architect's Call]* Wave 1 will fetch and verify live official program/LOI requirements from `https://foundation.mozilla.org/en/what-we-fund/fellowships/` and `https://fellowship.sites.openaifoundation.org/` (plus official URLs for the remaining Tier B watchlist items) into `data/fellowship-sources.json` (zero invented deadlines or tracks). Each submission-ready packet under `output/applications/` will include: (a) tailored `ai_fellow` CV (`.md`, `.docx`, `.pdf`), (b) tailored Statement of Purpose / Cover Letter (`.md`, `.docx`, `.pdf`), and (c) a `Portal_Application_Guide.md` mapping John's verified SSOT facts directly to the portal's specific LOI/short-answer prompts.
2. **Portfolio CV Publishing Mechanism & Count (`G5`):** *[Architect's Call]* Keep GitHub Pages serving directly from `main` (zero repo Settings change or bot-push loop risk). `scripts/build_portfolio_cvs.py` builds **6 pre-rendered PDF + DOCX CVs** using Headless Chrome under `assets/cv/` — `John_Victor_Aniekwe_Master_CV` (Hero primary **"Download Resume"** button) plus the **5 portfolio role tabs** (`DevSecOps_AI_Platform`, `Cloud_Solutions_Architect`, `Cloud_Infra_Linux`, `L3_Cloud_Support`, `AI_Fellow`). They are committed directly to `main`, and `cli/main.py check --mode ci` verifies their presence, `%PDF`/`PK` headers, and freshness against `data/profile-data.json`.
3. **Tiered SSOT Allowlist for "Currently Pursuing" & Proof-Repo Stacks (`G1`, `G3`, `G4`):** *[Architect's Call]*
   - Move CyberOps exam-syllabus tools (`Wireshark`, `tcpdump`, `NetFlow`, `EDR`, `MITRE ATT&CK`, `SIEM`, `IDS/IPS`, `NIST SP 800-61`) into a dedicated `pursuingSkills` block in `data/profile-data.json` (excluded from core `skillsMatrix`). `engine/scorer.py` lowers in-progress cert credit from `0.90` → `0.50` and does not count unverified `pursuingSkills` as production matches; Fact Judge v2 blocks citing them unless explicitly qualified as pursuing/training.
   - Add `Nice-Major/NovaPay` and `Nice-Major/sre-assessment` to `data/profile-data.json` `projects[]`. Fact Judge v2 enforces a **tiered allowlist** (employment skills vs. project-scoped skills vs. pursuing skills): project-repo technologies (`AWS SAM`, `DynamoDB`, `API Gateway`, `GitHub OIDC`, `Elastic Stack`, `OpenTelemetry`, `Prometheus`) may be cited when attributed to those projects (and count as verified hands-on portfolio skills in `scorer.py`), never misattributed to GVOC/TeKnowledge production roles.
4. **Daily Dispatch Fellowship Attachments & Milestone Deduplication (`G8`):** *[Architect's Call]* Track fellowship deadline alerts in a dedicated `output/state/fellowship_history.json` keyed by `(slug, milestone)` (`30d`, `14d`, `7d`, `new`) completely separate from commercial `opportunity_history.json` so deadline reminders re-surface reliably at each milestone without daily spam. The daily digest always displays active fellowships in its top section and reserves at most **1 auto-attached fellowship packet** (for newly discovered or `<= 14d` urgent fellowships) inside the existing 5-package / 10 MB SMTP cap; any fellowship can also be generated on demand via `python cli/main.py fellowships --tailor <slug>`.
5. **Role Template Precedence, 2-Page Cap & Test-Fixture Isolation (`G3`, `G5`):** *[Architect's Call]*
   - Role templates (`data/templates/roles/*.json`) activate only when the candidate profile matches John's SSOT (or when an explicit `template_id` is passed), preventing leakage into synthetic non-John test fixtures (e.g. `Taylor Example`).
   - `pruned_skills` acts as a crisp ~80–120 word base set that dynamically pulls in up to 4 additional verified JD-matched skills from `profile-data.json`, hard-capped at ~135 words so `9.8pt / 1.42` A4 CVs strictly stay within **2 pages**.
   - When `use_llm=True`, the LLM refines/adapts the selected role template's `summary` and `cover_letter_blueprint` for the target company/JD (rather than writing blind from scratch), then passes through Fact Judge v2.
   - `data/profile-data.json` remains the sole SSOT for `index.html`; `cli/main.py check --mode ci` verifies alignment between `profile-data.json` and `data/templates/roles/*.json`.
6. **8-Role Commercial Taxonomy Parity & Isolated `AI Fellow` Track (`G1`, `G8`):** *[Architect's Call]* Keep the existing 8 canonical commercial roles in `engine/competency.py` (`ROLE_TAXONOMY`) and `.github/workflows/career_feedback.yml` unchanged so all existing classifier/feedback contracts stay intact. CI parity verifies every commercial `targetTitle` in `data/profile-data.json` maps cleanly to one of the 8 roles, while `ai_fellow` runs as a dedicated first-class fellowship track (`data/templates/roles/ai_fellow.json` + `data/fellowship-sources.json` + `fellowshipTrack` metadata in `profile-data.json` powering the `index.html` AI Fellowship tab).

---

## 7. Decisions Left to the Builder

- Exact CSS color tokens, card shadows, and responsive breakpoints for `index.html` (maintaining clean executive typography, high contrast, and WCAG AA readability).
- Exact Python helper decomposition inside `scheduler/control_loop.py`, `discovery/fellowships.py`, and `scripts/build_portfolio_cvs.py`.
- Updating or extending existing unit tests only where intentional contract improvements apply (e.g., expanded score spread or WAT-date idempotency), while preserving 100% of existing invariant assertions (zero Credly, zero hallucination, 5 scoring dimensions summing to `1.0`, synthetic benchmarks `>= 75%`, unrelated titles `0.0`).
