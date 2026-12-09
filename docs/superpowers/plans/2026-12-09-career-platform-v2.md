# Career Platform V2 Implementation Plan

> **For agentic workers:** Execute via our native Swarm with strictly disjoint file ownership per worker (Wave 1 → Wave 1 Verifier → Wave 2 → Final Verifier). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the complete Career Platform V2 (Goals 1–8) across two waves: Wave 1 delivers the deterministic `Learn → Guard → Review → Score` control loop, fixes all 7 search/filter/scoring bugs, and launches the AI Fellowship stream with submission-ready Mozilla (Dec 17) & OpenAI (Jan 6) packets; Wave 2 delivers 9 researched role base templates, an executive `index.html` portfolio with pre-built downloadable Master & Role CVs (`assets/cv/`), Cloudflare Workers JIT `08:00 AM WAT` cron, and cross-platform cleanup.

**Architecture:** Zero-dependency Python 3.11+ stdlib backend + zero-build GitHub Pages portfolio (`Nice-Major/Nice-Major`) + Cloudflare Workers Cron Trigger (`infra/cloudflare-cron/`) firing GitHub `workflow_dispatch` at `07:48` & `07:55 WAT`, with durable state persisted on an orphan `state` branch. All tailoring and web copy remain strictly grounded in `data/profile-data.json` (SSOT) via a tiered Fact Judge v2 allowlist.

**Tech Stack:** Python 3.11+ stdlib (`urllib`, `json`, `re`, `xml.etree.ElementTree`, `concurrent.futures`, `zipfile`), pytest, Headless Chrome/Edge PDF rendering, static HTML/CSS/JS, Cloudflare Workers (`wrangler.toml` + ES module).

**Spec:** `docs/superpowers/specs/2026-12-09-career-platform-v2-design.md`

## Global Constraints
- **SSOT:** `data/profile-data.json` is authoritative. Never invent metrics, dates, employers, or certifications.
- **Confirmed Facts:** Phone `+2348130004114`; TeKnowledge tenure `October 2021 – July 31, 2026` (concurrent with GVOC `December 8, 2025 – Present`); 4 verified KPIs (`99.9%` uptime, `99%` L3 first-day RCA, `>60%` AI prediction success, `Under 15 minutes` IaC provisioning).
- **Zero External Trackers:** Zero `credly.com` / `youracclaim.com` URLs anywhere in generated artifacts.
- **Zero Paid/New PyPI Runtime Deps:** All new discovery, control-loop, and fellowship adapters use Python stdlib only.
- **Fixture Isolation:** Role templates (`data/templates/roles/*.json`) apply ONLY when the candidate matches John's SSOT (`"aniekwe" in candidate.full_name.lower()`) or `template_id` is explicitly passed; synthetic test profiles (e.g., `Taylor Example`) never inherit John's template prose.
- **Typography & File Hygiene:** `font-variant-ligatures: none`, `9.8pt / 1.42` A4 print CSS (max 2 pages), zero `(mailto:...)` text in `.docx`/PDFs, zero consecutive `---` dividers.
- **Test Contract:** All 634 existing unit/integration/E2E tests must remain green alongside all new V2 tests.

## Review Focus
1. **Multi-region remote phrasing (`"Remote - Americas, EMEA, APAC"`, `"remote-first"`, `"Remote - UTC+1"`):** Must be ADMITTED by `discovery/filters.py`, never falsely rejected as an incompatible region.
2. **Non-tech noise titles mentioning cloud tools (`"Enterprise Sales Manager - AWS"`, `"HR Support Specialist"`):** Must return `overall_score == 0.0` in `engine/scorer.py` and be rejected by `ats_providers.py:filter_role_matches()`.
3. **Pursuing vs. Project vs. Employment attribution in Fact Judge v2:** Claiming `Wireshark`/`MITRE ATT&CK` as production experience (without `"pursuing"`/`"training"`) MUST fail Fact Judge v2; citing `AWS SAM`/`DynamoDB` attributed to `NovaPay` MUST pass; attributing `AWS SAM` to `GVOC` MUST fail.
4. **Fellowship milestone re-alerting without daily spam:** An active fellowship due in 14 days must alert once at `14d`, stay quiet on day 13, and re-alert once at `7d` via `output/state/fellowship_history.json`.
5. **Dry-run isolation & WAT-date idempotency:** Running `--dry-run` must NEVER mutate `live_runs`, `skill_gap_days`, or `adaptive_policy` in `learning_state.json`, and a run completing at `07:55 WAT` must record the WAT date so the `07:55` backup / `08:15` fallback skips cleanly without duplicate email.

---

## Wave 1 Tasks (Parallel Disjoint Ownership)

### Task 1 (`control-loop-dev`): SSOT Enrichment, Declarative Goal Contract, Control Loop & Fact Judge v2

**Files:**
- Modify: `data/profile-data.json`
- Create: `config/goal_contract.json`
- Create: `scheduler/control_loop.py`
- Modify: `scheduler/self_learning.py`
- Modify: `tailoring/llm_tailor.py`
- Test: `tests/test_control_loop.py`

**Interfaces:**
- Produces in `data/profile-data.json`:
  - `projects`: list of dicts (`name`, `repo_url`, `role_context`, `description`, `technologies`) containing `Nice-Major/NovaPay` and `Nice-Major/sre-assessment`.
  - `pursuingSkills`: list of strings (CyberOps syllabus topics moved out of `skillsMatrix.observability_monitoring`).
  - `fellowshipTrack`: dict (`headline`, `summary`, `themes`, `targetPrograms`) for portfolio & fellowship lens.
  - Typo fix: `"IT Operation Specialist"` → `"IT Operations Specialist"`.
- Produces in `config/goal_contract.json`: JSON object with `schema_version: 1`, `goals`: list of 8 entries `G1`..`G8` (`id`, `title`, `status`, `owner_modules`, `invariants`, `thresholds`).
- Produces in `scheduler/control_loop.py`:
  - `load_goal_contract(path: Path = DEFAULT_GOAL_CONTRACT_PATH) -> Dict[str, Any]`
  - `run_ci_guard(project_root: Path) -> Dict[str, Any]` (returns `{"passed": bool, "checks": [...], "failures": [...]}`)
  - `validate_pre_dispatch_artifacts(attachments: Sequence[Tuple[str, bytes]], max_mb: float = 10.0) -> Tuple[bool, List[str]]`
  - `build_admin_status(project_root: Path, state_dir: Path) -> Dict[str, Any]`
  - `render_daily_control_report(run_snapshot: Dict[str, Any], learning_res: Dict[str, Any], contract: Dict[str, Any], output_dir: Optional[Path] = None) -> Dict[str, Any]`
- Produces in `scheduler/self_learning.py`:
  - `learning_state.json` separates `live_runs` and `dry_runs` (keeping `runs` alias synced to `live_runs` for backward compatibility); `record_daily_run_and_learn(..., dry_run=True)` appends ONLY to `dry_runs` and leaves `live_runs`, `skill_gap_days`, `provider_stats`, and `adaptive_policy` untouched.
  - Non-inflated G3 tailoring rubric: `llm_succeeded > 0` unlocks `25/25`, deterministic-only capped at `20/25`.
- Produces in `tailoring/llm_tailor.py`:
  - `verify_grounded_text(generated_text: str, profile: CandidateProfile, job_text: str = "") -> Tuple[bool, List[str]]` upgraded with tiered allowlist: blocks unheld certs (`CKA`, `CKAD`, `AZ-104`, `AZ-305`, `GCP ACE`, `CISSP`, `SOC 2` unless in JD-only phrasing), blocks `pursuingSkills` unless qualified by `pursuing|studying|training|in progress`, and checks project-only skills (`NovaPay` / `sre-assessment`) aren't misattributed to `GVOC`/`TeKnowledge`.

- [ ] **Step 1:** Write failing tests in `tests/test_control_loop.py` covering `load_goal_contract`, `run_ci_guard`, `validate_pre_dispatch_artifacts` (`%PDF`/`PK` headers), dry-run isolation in `self_learning.py`, and Fact Judge v2 tiered checks (Review Focus #3 & #5).
- [ ] **Step 2:** Run `pytest tests/test_control_loop.py -v` to confirm failure.
- [ ] **Step 3:** Update `data/profile-data.json`, create `config/goal_contract.json` & `scheduler/control_loop.py`, harden `scheduler/self_learning.py` & `tailoring/llm_tailor.py`.
- [ ] **Step 4:** Run `pytest tests/test_control_loop.py tests/test_self_learning.py tests/test_llm_tailor.py -v` and confirm 100% PASS.

---

### Task 2 (`search-scorer-dev`): Exhaustive Job Search, Filter Hardening & De-Compressed Scoring

**Files:**
- Modify: `discovery/filters.py`
- Modify: `discovery/verifier.py`
- Modify: `discovery/sources.py`
- Modify: `discovery/ats_providers.py`
- Modify: `discovery/board_registry.py`
- Modify: `data/company-boards.json`
- Modify: `engine/competency.py`
- Modify: `engine/scorer.py`
- Test: `tests/test_v2_search_scorer.py`

**Interfaces:**
- Consumes from Task 1: `profile.projects` (list of project dicts) and `pursuingSkills` (excluded from core `skillsMatrix`).
- Produces in `discovery/filters.py`:
  - Explicit incompatible-region allowlist replacing the wildcard regex at line 210 + positive multi-region override (`"Remote - Americas, EMEA, APAC"` → eligible; `"remote-first"` / `"Remote - UTC+1"` → eligible; `"UK only"` / `"EU residents only"` → rejected unless visa/Nigeria/EMEA/Global present).
  - Sentence-scoped `NO_SPONSORSHIP_PATTERNS` + expanded visa phrases (`eu blue card`, `global talent visa`, `tier 2`, `certificate of sponsorship`) + `title` included in `visa_ok`.
- Produces in `discovery/verifier.py`:
  - `verify_opportunities(opportunities, offline_mode=False, drop_inactive=False, max_age_days=45)`: when `drop_inactive=True`, drops `is_active == False` and stale postings (`posted_date` older than `max_age_days` using live `datetime.now(timezone.utc)`).
- Produces in `discovery/sources.py` & `discovery/ats_providers.py` & `discovery/board_registry.py`:
  - `RemoteOKAdapter` `max_bytes=4*1024*1024`; concurrent non-ATS adapter execution with `10s` timeout; `JobicyAdapter` multi-tag queries; `ArbeitnowAdapter` pages 1–3; new `HimalayasAdapter` (`himalayas`) and `WorkingNomadsAdapter` (`workingnomads`) registered in `SourceRegistry`.
  - Tightened `filter_role_matches()` rejecting bare non-tech `support`/`system`/`platform`/`administrator`/`specialist` titles.
  - Geo-yield backoff in `board_registry.py` (21-day cooldown after 3 scans with 0 eligible) + seeded EMEA/global-remote companies across all 6 ATS in `data/company-boards.json`.
- Produces in `engine/competency.py` & `engine/scorer.py`:
  - Compound token-rule title matcher supporting `AWS Cloud Engineer`, `Kubernetes Engineer`, `MLOps Engineer`, `AI Infrastructure Engineer`, `Production Engineer`, `Azure Solutions Architect` with explicit non-tech blocklist (`Sales`, `Marketing`, `HR`, `Recruiting`, `Copywriter` → `0.0`).
  - Expanded `CANONICAL_TECH_MAP` (+70 real market skills) + de-compressed 5-dimension scoring (`Skills 35%`, `Title 25%`, `Metrics 15%` with `\bha\b`/`\bai\b`/`\bml\b` boundaries, `Mobility 15%`, `Certs 10%` with `0.50` credit for pursuing certs) producing `>= 15 pt` spread across diverse JDs while keeping all synthetic benchmarks `>= 75%`.

- [ ] **Step 1:** Write failing tests in `tests/test_v2_search_scorer.py` covering Review Focus #1 (`remote-first`, `"Remote - Americas, EMEA, APAC"`, `"UK only"`), Review Focus #2 (non-tech noise titles → `0.0`), `drop_inactive=True`, `HimalayasAdapter`/`WorkingNomadsAdapter`, and score spread `>= 15 pts`.
- [ ] **Step 2:** Run `pytest tests/test_v2_search_scorer.py -v` to confirm failure.
- [ ] **Step 3:** Implement fixes across `discovery/*`, `data/company-boards.json`, and `engine/*`.
- [ ] **Step 4:** Run `pytest tests/test_v2_search_scorer.py tests/test_discovery.py tests/test_ats_discovery.py tests/test_matching.py -v` and confirm 100% PASS.

---

### Task 3 (`fellowship-dev`): Dedicated AI Fellowship Stream + Mozilla (Dec 17) & OpenAI (Jan 6) Packets

**Files:**
- Create: `data/fellowship-sources.json`
- Create: `discovery/fellowships.py`
- Create: `data/templates/roles/ai_fellow.json`
- Create: `output/applications/Mozilla_Foundation_Fellowship_2027/` (CV, SOP, `Portal_Application_Guide.md` in `.md`/`.docx`/`.pdf`)
- Create: `output/applications/OpenAI_Foundation_Fellowship_2027/` (CV, SOP, `Portal_Application_Guide.md` in `.md`/`.docx`/`.pdf`)
- Test: `tests/test_fellowships.py`

**Interfaces:**
- Produces in `data/fellowship-sources.json`: Tier A structured feeds (Gates Workday CXS JSON, ReliefWeb API v2, filtered OFA/UN Talent RSS, curated AI-for-good ATS boards) + Tier B verified cohort watchlist (Mozilla Foundation Dec 17 2026, OpenAI Foundation Jan 6 2027, Gates Africa AI Fellows, AU Digital & Innovation Fellowship, Code for Africa, SATAF Nigeria, SPAR, AI Safety Nigeria, Data.org CAN) with live-verified URLs, deadlines, and eligibility rules.
- Produces in `discovery/fellowships.py`:
  - `FellowshipOpportunity` dataclass (`slug`, `title`, `organization`, `url`, `deadline`, `days_remaining`, `location`, `eligibility_reason`, `source`, `summary`, `alert_milestone`, `tags`)
  - `evaluate_fellowship_eligibility(item: Dict[str, Any]) -> Tuple[bool, str]` (allows Nigeria/Abuja/Lagos/Africa/Global Remote/Visa Sponsored; hard-rejects US/UK/Canada auth-only without sponsorship & PhD/Faculty-only)
  - `fetch_fellowships(sources_path: Path = ..., history_path: Path = ..., offline_mode: bool = False, now: Optional[datetime] = None) -> Dict[str, Any]` returning `{"active": [...], "alerts": [...], "watchlist_checked": int, "sources_telemetry": {...}}`
  - `record_fellowship_alerts(alerts: Sequence[FellowshipOpportunity], history_path: Path, now: Optional[datetime] = None) -> None` (persists `(slug, milestone)` in `output/state/fellowship_history.json` for `30d`, `14d`, `7d`, `new` — Review Focus #4)
  - `generate_fellowship_packet(profile: CandidateProfile, fellowship: FellowshipOpportunity, output_dir: Path, use_llm: bool = False) -> Dict[str, Any]` (renders tailored `ai_fellow` CV + Statement of Purpose in `.md`/`.docx`/`.pdf` + `Portal_Application_Guide.md`).
- Produces in `data/templates/roles/ai_fellow.json`: Declarative JSON template matching the shared Role Template schema (`template_id`, `display_name`, `target_titles`, `headline`, `summary`, `skill_category_order`, `pruned_skills`, `bullet_priority_keywords`, `ats_keyword_bank`, `certification_priority`, `cover_letter_blueprint`).

- [ ] **Step 1:** Live-verify Mozilla Foundation & OpenAI Foundation official portal details via web fetch/search so zero facts or deadlines are guessed.
- [ ] **Step 2:** Write failing tests in `tests/test_fellowships.py` covering eligibility gate (allows Abuja/Nigeria/Global; rejects Anthropic US/UK/CA-only & Schmidt PhD-only), Workday CXS & ReliefWeb mock parsing, milestone re-alerting at `30d`→`14d`→`7d` without daily spam (Review Focus #4), and packet generation.
- [ ] **Step 3:** Create `data/fellowship-sources.json`, `data/templates/roles/ai_fellow.json`, and `discovery/fellowships.py`.
- [ ] **Step 4:** Generate verified submission-ready packets for **Mozilla Foundation Fellowship (Dec 17, 2026)** and **OpenAI Foundation Fellowship (Jan 6, 2027)** and verify every PDF/DOCX passes `%PDF`/`PK`, zero Credly, and zero Fact Judge violations.
- [ ] **Step 5:** Run `pytest tests/test_fellowships.py -v` and confirm 100% PASS.

---

## Wave 2 Tasks (Launched After Wave 1 Verifier Passes)

### Task 4 (`templates-cv-dev`): 8 Commercial + Master Role Templates & Document Quality Upgrade

**Files:**
- Create: `data/templates/roles/manifest.json`
- Create: `data/templates/roles/master_cv.json`, `devops_core.json`, `devsecops.json`, `platform_sre.json`, `cloud_architect.json`, `ai_cloud_architect.json`, `cloud_infra_linux.json`, `l3_cloud_support.json`
- Create: `tailoring/role_templates.py`
- Modify: `tailoring/cv_tailor.py`, `tailoring/letter_tailor.py`, `tailoring/pdf_renderer.py`, `tailoring/rebuilder.py`
- Create: `scripts/build_portfolio_cvs.py`
- Test: `tests/test_role_templates.py`

**Interfaces:**
- Produces in `tailoring/role_templates.py`:
  - `resolve_role_template(target_role: str, template_id: Optional[str] = None) -> Optional[Dict[str, Any]]`
  - `should_apply_role_template(profile: CandidateProfile, template_id: Optional[str] = None) -> bool` (True only for John's SSOT or explicit `template_id`, protecting synthetic test fixtures!)
- Upgrades `cv_tailor.py`, `letter_tailor.py`, `pdf_renderer.py`:
  - Fix `pdf_renderer.py:116,214` `(mailto:...)` leak in `.docx` & fallback PDFs; fix double `---` in `cv_tailor.py:382-386`.
  - Upgrade print CSS to `9.8pt / 1.42` clean 2-page A4 layout with pruned competencies (~80–120 words base + up to 4 JD-matched skills, capped at ~135 words) and clean typographic dashes.
  - Eliminate clunky `"Directly aligned with this role across..."` and verbatim raw-bullet stitching by driving deterministic & LLM-polished prose from each template's `summary` and 4-part `cover_letter_blueprint`.
- Runs `scripts/build_portfolio_cvs.py` to generate the 6 pre-built Headless Chrome PDFs + DOCXs under `assets/cv/`:
  - `John_Victor_Aniekwe_Master_CV.pdf` / `.docx`
  - `John_Victor_Aniekwe_DevSecOps_AI_Platform_CV.pdf` / `.docx`
  - `John_Victor_Aniekwe_Cloud_Solutions_Architect_CV.pdf` / `.docx`
  - `John_Victor_Aniekwe_Cloud_Infra_Linux_CV.pdf` / `.docx`
  - `John_Victor_Aniekwe_L3_Cloud_Support_CV.pdf` / `.docx`
  - `John_Victor_Aniekwe_AI_Fellow_CV.pdf` / `.docx`

---

### Task 5 (`portfolio-dev`): Executive Web Portfolio Rebuild (`index.html`)

**Files:**
- Modify: `index.html`
- Test: `tests/test_portfolio.py`

**Interfaces:**
- Consumes: `data/profile-data.json` (with `projects`, `pursuingSkills`, `fellowshipTrack`, `kpiMetrics`, `stepconSolutions`) and `assets/cv/John_Victor_Aniekwe_*_CV.{pdf,docx}`.
- Builds a visually distinct, recruiter-grade web showcase (NOT a printed CV clone):
  - Sticky Hero Role Switcher (`All / Overview`, `DevSecOps & AI Platform`, `Cloud Architect`, `Cloud Infra & Linux`, `L3 Cloud Support`, `AI Fellowship`) dynamically updating Hero headline/summary, filtering/reordering Capabilities, hiding 0-bullet experience cards, and updating the secondary role-CV download link.
  - Primary Hero CTA **"Download Resume (PDF)"** + **"DOCX"** pointing to `assets/cv/John_Victor_Aniekwe_Master_CV.pdf` / `.docx`.
  - 4-card Verified KPI Proof Strip, Featured Engineering Projects (`NovaPay`, `sre-assessment`, GVOC AI Platform), Credentials with status pills (`Active` / `Training` / `Pursuing`, fixed `"Expired"` tense), Stepcon Solutions (`RC - 8284984`), OpenGraph meta tags, `font-variant-ligatures: none`, inline fallback data for `file://`, and recruiter-ready footer.
  - Verified visually via headless browser screenshot + DOM assertion tests (`tests/test_portfolio.py`).

---

### Task 6 (`ops-integration-dev`): Pipeline Integration, CLI (`status`/`check`/`fellowships`), JIT Cloudflare Cron, Workflow & Cleanup

**Files:**
- Modify: `scheduler/daily_dispatch.py`
- Modify: `dispatch/digest.py`
- Modify: `cli/main.py`
- Modify: `.github/workflows/daily_dispatch.yml`
- Create: `infra/cloudflare-cron/wrangler.toml`, `infra/cloudflare-cron/src/index.js`, `infra/cloudflare-cron/README.md`
- Create: `docs/PLATFORM_CLEANUP_RUNBOOK.md`
- Modify: `scripts/schedule_task.ps1`, `README.md`, `PROJECT.md`
- Cleanup: remove stale local `output/tailored/` and outdated `output/gates_foundation*` directories
- Test: `tests/test_v2_integration.py`

**Interfaces:**
- Wires `drop_inactive=True`, WAT-date idempotency (`compute_wat_delivery_metrics()["wat_date"]`), `validate_pre_dispatch_artifacts()`, `fetch_fellowships()` (with top digest section + 1 reserved urgent attachment slot inside 5-pkg/10MB cap), and `render_daily_control_report()` into `scheduler/daily_dispatch.py` & `dispatch/digest.py`.
- Wires `cli/main.py status`, `cli/main.py check --mode ci`, and `cli/main.py fellowships [--live] [--tailor <slug>]`.
- Updates `.github/workflows/daily_dispatch.yml`: removes `'sequential'` default so bandit activates, adds orphan `state` branch durable sync (`permissions: contents: write`), sets fallback cron to `15 7 * * *` (`08:15 WAT` DR fallback), runs `cli/main.py check --mode ci` guard, and publishes unified control report to `$GITHUB_STEP_SUMMARY`.
- Creates ready-to-deploy `infra/cloudflare-cron/` (`07:48` + `07:55 WAT` → GitHub `workflow_dispatch` with 2x retry) + `cron-job.org` Day-1 bridge guide + `docs/PLATFORM_CLEANUP_RUNBOOK.md`.
