# Project: Career Platform V2 & Stepcon Solutions Operating System

## Architecture
A unified, zero-dependency Python 3.11+ Career & Fellowship Operating System paired with a zero-build executive GitHub Pages portfolio (`Nice-Major/Nice-Major`), pre-built downloadable ATS Master & Role CVs (`assets/cv/`), deterministic `Learn -> Guard -> Review -> Score` control loop, dedicated AI Fellowship stream, Cloudflare Workers JIT `08:00 AM WAT` cron trigger, and Stepcon Solutions (`RC - 8284984`) B2B consultancy pipeline.

```
C:\Users\user\Downloads\Career Development\   (GitHub: Nice-Major/Nice-Major)
├── index.html                           # Executive recruiter-facing GitHub Pages web showcase
├── assets/cv/                           # 6 pre-built ATS PDF + DOCX CVs (Master + 5 role lenses)
├── config/
│   ├── settings.py                      # Environment variables & zero-cost runtime config
│   └── goal_contract.json               # Declarative G1..G8 contract, invariants & thresholds
├── data/
│   ├── profile-data.json                # Single Source of Truth (SSOT) + proof repos + pursuingSkills
│   ├── company-boards.json              # Curated EMEA/Africa/Global-remote boards across 6 ATS
│   ├── fellowship-sources.json          # Tier A structured feeds + Tier B verified cohort watchlist
│   └── templates/roles/                 # 9 researched SSOT-grounded JSON templates + manifest.json
├── ingestion/
│   ├── models.py                        # CandidateProfile, StepconProfile, projects & fellowshipTrack
│   ├── parser.py                        # Profile JSON loader & validator
│   └── text_utils.py                    # Ligature repair (sanitize_ligatures) & safe filenames
├── engine/
│   ├── competency.py                    # 8-role taxonomy, compound title matcher, +70 canonical tools
│   └── scorer.py                        # De-compressed 5-dimension 0-100 scorer & gap analysis
├── tailoring/
│   ├── role_templates.py                # Role template resolver with synthetic-fixture isolation
│   ├── cv_tailor.py                     # ATS CV generator (9.8pt/1.42 A4, 2-page budget)
│   ├── letter_tailor.py                 # Template-driven human-grade STAR cover letter generator
│   ├── llm_tailor.py                    # Optional LLM polish + Fact Judge v2 tiered allowlist
│   ├── pdf_renderer.py                  # Headless Chrome PDF + clean DOCX renderer (zero mailto leak)
│   └── rebuilder.py                     # Markdown/HTML -> PDF recompiler & page-budget checker
├── discovery/
│   ├── sources.py                       # Concurrent zero-cost APIs (RemoteOK 4MB, Jobicy, Arbeitnow, Himalayas, WorkingNomads, Remotive, WWR)
│   ├── ats_providers.py                 # 6-ATS scanner (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Personio)
│   ├── board_registry.py                # Rotating ATS board registry with 21-day geo-yield backoff
│   ├── filters.py                       # Multi-region/UTC+1/Nigeria/Africa remote & visa eligibility filter
│   ├── verifier.py                      # HTTP/DOM active check + drop_inactive & 45-day freshness gate
│   └── fellowships.py                   # AI Fellowship discovery (Workday CXS, ReliefWeb v2, RSS, Watchlist) & packet builder
├── dispatch/
│   ├── digest.py                        # Inline-CSS HTML & plain-text digest with top AI Fellowships section
│   └── mailer.py                        # SMTP dispatcher, 10MB cap guard & dry-run .eml exporter
├── scheduler/
│   ├── control_loop.py                  # Learn -> Guard -> Review -> Score engine, CI guard & admin status
│   ├── self_learning.py                 # Dry-run-isolated MAPE-K telemetry, UCB1 ATS bandit & 0-100 rubric
│   ├── daily_dispatch.py                # WAT-date idempotent daily orchestrator (Commercial + Fellowships + Stepcon)
│   ├── opportunity_history.py           # SHA-256 deduplication across daily runs
│   ├── workflow_feedback.py             # Aggregate role preference feedback (never mutates SSOT)
│   └── workflow_optimizer.py            # Daily workflow self-review & optimization audit
├── cli/
│   └── main.py                          # Unified CLI: status, check, fellowships, eval, tailor, apply, discover, digest, audit, learn, feedback, stepcon, rebuild, correct
├── consultancy/
│   ├── tenders.py                       # Stepcon Solutions (RC - 8284984) tender discovery & scoring
│   └── proposals.py                     # B2B commercial proposal generator
├── infra/cloudflare-cron/
│   ├── wrangler.toml                    # 06:48 & 06:55 UTC (07:48 & 07:55 WAT) Cloudflare Cron Triggers
│   ├── src/index.js                     # Zero-cost Worker dispatching GitHub workflow_dispatch with 2x retry
│   └── README.md                        # 3-min Wrangler deploy + cron-job.org Day-1 bridge + PAT rotation
├── .github/workflows/
│   └── daily_dispatch.yml               # CI guard + adaptive bandit + orphan `state` branch + DR fallback cron
├── scripts/
│   ├── build_portfolio_cvs.py           # Deterministic Headless Chrome builder for assets/cv/ (6 PDF + 6 DOCX)
│   └── schedule_task.ps1                # Optional local Windows Task Scheduler backup (`-Live` / `-DryRun`)
├── docs/
│   ├── PLATFORM_CLEANUP_RUNBOOK.md      # Canonical platform map & 1-min Apps Script Code.gs retirement checklist
│   └── superpowers/                     # V2 design spec & implementation plan
├── output/applications/                 # Preserved submission-ready packets (Gates, Mozilla 2027, OpenAI 2027)
├── tests/                               # Comprehensive unit & V2 integration test suite
└── e2e_tests/                           # 5-Tier opaque-box & adversarial E2E test suite
```

## Career Platform V2 Goals (G1–G8)
| Goal | Scope | Key Modules | Status |
|---|---|---|---|
| **G1** | Deterministic `Learn -> Guard -> Review -> Score` Control Loop | `config/goal_contract.json`, `scheduler/control_loop.py`, `scheduler/self_learning.py`, `tailoring/llm_tailor.py` | `implemented` |
| **G2** | Exhaustive, High-Precision Job Search, Filtering & De-Compressed Ranking | `discovery/*`, `data/company-boards.json`, `engine/competency.py`, `engine/scorer.py` | `implemented` |
| **G3** | Researched Role Base Templates & Grounded Tailoring | `data/templates/roles/`, `tailoring/role_templates.py`, `tailoring/cv_tailor.py`, `tailoring/letter_tailor.py`, `tailoring/pdf_renderer.py` | `implemented` |
| **G4** | Prior-Art Integration & Cross-Platform Cleanup | `data/profile-data.json`, `docs/PLATFORM_CLEANUP_RUNBOOK.md` | `implemented` |
| **G5** | Executive Portfolio & Clean Downloadable Master CV | `index.html`, `scripts/build_portfolio_cvs.py`, `assets/cv/` | `implemented` |
| **G6** | Guaranteed Just-In-Time `08:00 AM WAT` Mail Arrival | `infra/cloudflare-cron/`, `scheduler/daily_dispatch.py`, `.github/workflows/daily_dispatch.yml` | `implemented` |
| **G7** | Administrator Clarity & Operational Craft | `scheduler/control_loop.py`, `cli/main.py` (`status`, `check`) | `implemented` |
| **G8** | Dedicated AI Fellowship Discovery & Tailoring Stream | `data/fellowship-sources.json`, `discovery/fellowships.py`, `data/templates/roles/ai_fellow.json`, `dispatch/digest.py` | `implemented` |

## Interface Contracts

### Control Loop & Guard (`scheduler/control_loop.py`)
- `load_goal_contract(path) -> dict`
- `run_ci_guard(project_root) -> {"passed": bool, "checks": list, "failures": list}`
- `validate_pre_dispatch_artifacts(attachments, max_mb=10.0) -> (bool, list[str])`
- `build_admin_status(project_root, state_dir) -> dict`
- `render_daily_control_report(run_snapshot, learning_res, contract, output_dir) -> dict`

### AI Fellowship Stream (`discovery/fellowships.py`)
- `evaluate_fellowship_eligibility(item) -> (bool, str)`
- `fetch_fellowships(sources_path, history_path, offline_mode=False, now=None) -> dict`
- `record_fellowship_alerts(alerts, history_path, now=None) -> None`
- `generate_fellowship_packet(profile, fellowship, output_dir, use_llm=False) -> dict`

### Core Career Pipeline
- `scorer.evaluate_job(candidate, job_text) -> MatchResult` (5 dimensions summing to 1.0)
- `cv_tailor.generate_cv(candidate, job_text, target_role, output_format="md") -> str`
- `letter_tailor.generate_cover_letter(candidate, job_text, target_role, company_name="") -> str`
- `verifier.verify_opportunities(opportunities, offline_mode=None, drop_inactive=False, max_age_days=45) -> list`
- `digest.build_digest_email(opportunities, candidate=None, date_str=None, ..., fellowships=None) -> MIMEMultipart`
- `consultancy.evaluate_tender(stepcon, tender_text)` / `generate_proposal(stepcon, tender)`

## Code Layout
All canonical code lives under `C:\Users\user\Downloads\Career Development\` (remote: `https://github.com/Nice-Major/Nice-Major`). Stepcon Solutions' `HardwareEngine.gs` remains decoupled in Google Workspace.
