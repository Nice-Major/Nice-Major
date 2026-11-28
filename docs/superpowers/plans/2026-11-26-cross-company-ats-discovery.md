# Cross-Company ATS Job Discovery Implementation Plan

> **For agentic workers:** Implementing natively task-by-task using TDD and verification before completion. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable role-title-driven, zero-company-name cross-company job search across 6 live ATS platforms (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Personio) with both sequential and seeded-random fair rotation, self-refreshing MIT slug catalogs, backoff/rate-limiting, CLI `discover`, and daily 8:00 AM GitHub Actions integration.

**Architecture:** Three focused discovery modules (`board_registry.py`, `catalog_sync.py`, `ats_providers.py`) feed into `discovery/sources.py`, `scheduler/daily_dispatch.py`, and `cli/main.py`. State persists atomically in `output/state/ats_board_registry.json` (already cached by GitHub Actions) and auto-rebuilds from curated seeds + MIT GitHub catalogs if evicted. All 6 ATS providers run concurrently inside bounded wall-clock and politeness budgets.

**Tech Stack:** Python 3.11+ standard library (`urllib`, `json`, `csv`, `xml.etree.ElementTree`, `concurrent.futures`, `random`, `hashlib`, `pathlib`, `re`, `time`), `pytest` for hermetic testing.

**Spec:** `docs/superpowers/specs/2026-11-26-cross-company-ats-discovery-design.md`

## Global Constraints
- Zero paid/metered APIs; Python standard library only for all runtime discovery code.
- Never use Common Crawl (`CCBot`) for Lever; respect `jobs.lever.co/robots.txt` (`Crawl-delay: 1`).
- Offline/dry-run modes and all `pytest` tests must remain 100% hermetic (zero live network).
- Preserve all existing curated boards, profile filters, `opportunity_history.json` deduplication, `fetch_opportunities(query_roles=None)` backward compatibility, and all existing tests.
- Never send live email during discovery testing or live validation.

## Review Focus
1. Corrupted or partially written `output/state/ats_board_registry.json` -> recover gracefully from curated seeds without crashing.
2. Mid-batch timeout or HTTP `429` circuit breaker -> advance sequential/random cursors ONLY for attempted boards so unattempted boards are not skipped.
3. SmartRecruiters board with 50+ title matches -> cap detail fetches at 15/board and respect wall-clock budget.
4. Lever bare slug returning `404` on US host when company is EU-hosted -> perform one-time `api.eu.lever.co` fallback for unverified bare slugs and re-key to `eu:{slug}` on HTTP 200.
5. Custom `--role` query (e.g., `"AI Fellow"`) in `cli discover` -> match custom title tokens accurately and never drop eligible results even if Cloud/DevOps profile score is 0.

---

### Task 1: Persisted Board Registry, URL Harvesting & Fair Rotation (`discovery/board_registry.py`)

**Files:**
- Create: `discovery/board_registry.py`
- Test: `tests/test_ats_discovery.py`

**Interfaces:**
- Produces:
  - `SUPPORTED_ATS_PROVIDERS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "personio")`
  - `validate_slug(provider: str, slug: str) -> Optional[str]`
  - `extract_ats_board_from_url(url: str) -> Optional[Tuple[str, str]]`
  - `BoardRegistry` class with `load(path)`, `save()`, `upsert_board(provider, slug, company, source)`, `harvest_from_opportunities(opportunities)`, `select_batch(provider, batch_size, mode, seed=None, now=None) -> List[Dict[str, Any]]`, `commit_attempt(provider, slug, http_status, job_count=0, match_count=0, eligible_count=0, now=None, rekey_slug=None)`, `advance_rotation(provider, attempted_slugs, mode, seed=None)`, `catalog_needs_sync(provider, max_age_days=7, now=None) -> bool`, `mark_catalog_synced(provider, now=None)`, `provider_summary(provider) -> Dict[str, int]`

- [ ] **Step 1:** Implement `discovery/board_registry.py` with atomic `.tmp` + `replace()` persistence, slug validation & reserved-route blocklist, URL harvester for all 6 ATS domains, 20% LRU priority pool (`curated`/`env` or `eligible_count > 0`, 24h cooldown), 80% sequential/seeded-random cycle exploration without starvation, atomic attempted-only cursor advancement, and 404/empty/429/5xx backoff transitions.
- [ ] **Step 2:** Write unit tests in `tests/test_ats_discovery.py` covering slug validation, URL harvesting, corruption recovery, sequential wrap-around, seeded-random cycle coverage without repeats, mid-batch cutoff cursor atomicity, LRU priority rotation, and all backoff transitions.

---

### Task 2: MIT Open Catalog Sync (`discovery/catalog_sync.py`)

**Files:**
- Create: `discovery/catalog_sync.py`
- Test: `tests/test_ats_discovery.py`

**Interfaces:**
- Consumes: `BoardRegistry`, `validate_slug` from `discovery/board_registry.py`
- Produces:
  - `CATALOG_SOURCES: Dict[str, List[Dict[str, str]]]`
  - `parse_kalil_csv(provider: str, csv_text: str) -> List[Tuple[str, str]]` (detects `jobs.eu.lever.co` -> `eu:{slug}`)
  - `parse_feashliaa_json(provider: str, json_text: str) -> List[Tuple[str, str]]`
  - `sync_provider_catalog(registry: BoardRegistry, provider: str, force: bool = False, max_age_days: int = 7, fetcher: Optional[Callable] = None, timeout: int = 15) -> Dict[str, int]`
  - `sync_all_catalogs(registry: BoardRegistry, providers: Sequence[str], force: bool = False, max_age_days: int = 7, fetcher: Optional[Callable] = None) -> Dict[str, Dict[str, int]]`

- [ ] **Step 1:** Implement `discovery/catalog_sync.py` parsing both `kalil0321/ats-scrapers` CSVs (`name,slug,url` and legacy `name,url`) and `Feashliaa/job-board-aggregator` JSON slug arrays with graceful network-failure fallback.
- [ ] **Step 2:** Add unit tests verifying CSV parsing (including Lever EU URL detection), JSON parsing, reserved-slug rejection, 7-day cadence skipping, and network failure degradation.

---

### Task 3: Pluggable 6-ATS Live Fetch Engine (`discovery/ats_providers.py`)

**Files:**
- Create: `discovery/ats_providers.py`
- Test: `tests/test_ats_discovery.py`

**Interfaces:**
- Consumes: `BoardRegistry` (`discovery/board_registry.py`), `sync_provider_catalog` (`discovery/catalog_sync.py`), `JobOpportunity` (`discovery/models.py`), `evaluate_opportunity_eligibility` (`discovery/filters.py`)
- Produces:
  - `ATS_PROVIDER_PROFILES: Dict[str, ATSProviderProfile]`
  - `filter_role_matches(opportunities: List[JobOpportunity], query_roles: Optional[List[str]]) -> List[JobOpportunity]`
  - `parse_provider_postings(provider: str, slug: str, company: str, body: bytes, detail_fetcher=None, query_roles=None, max_detail_fetches=15) -> List[JobOpportunity]`
  - `run_ats_provider_scan(provider: str, registry: BoardRegistry, query_roles=None, boards_per_provider=40, mode="sequential", seed=None, save_state=True, sync_catalog=True, force_sync=False, fetcher=None, wall_clock_cap=None) -> Tuple[List[JobOpportunity], Dict[str, Any]]`
  - `run_multi_ats_discovery(providers=..., registry_path=..., query_roles=None, boards_per_provider=40, mode="sequential", seed=None, save_state=True, sync_catalog=True, force_sync=False, fetcher=None, limit=2000) -> Tuple[List[JobOpportunity], Dict[str, Dict[str, Any]]]`

- [ ] **Step 1:** Implement all 6 parsers (`greenhouse`, `lever` US/EU + country preservation + ms epoch date, `ashby`, `smartrecruiters` 3-page pagination + title-first ≤15 detail fetch, `workable` `telecommuting` + country preservation, `personio` XML + HTML strip + homeoffice detection) with per-provider concurrency, pacing, wall-clock budget, Lever one-time US->EU 404 fallback, `429` circuit breaker, post-eligibility `eligible_count` feedback into registry, and outer parallel provider execution.
- [ ] **Step 2:** Add unit tests covering all 6 parsers, SmartRecruiters 2-step detail cap, Lever EU fallback re-keying, Workable `429` circuit breaker, wall-clock cutoff, and custom `--role` matching.

---

### Task 4: Wire `discovery/sources.py`, `data/company-boards.json`, `scheduler/daily_dispatch.py`, `scheduler/workflow_optimizer.py`, `cli/main.py`, and CI

**Files:**
- Modify: `data/company-boards.json`
- Modify: `discovery/sources.py`
- Modify: `scheduler/daily_dispatch.py`
- Modify: `scheduler/workflow_optimizer.py`
- Modify: `cli/main.py`
- Modify: `.github/workflows/daily_dispatch.yml`
- Modify: `.env.example`

- [ ] **Step 1:** Update `data/company-boards.json` to include empty bootstrap arrays for `smartrecruiters`, `workable`, `personio`.
- [ ] **Step 2:** Update `discovery/sources.py`: register SmartRecruiters/Workable/Personio in `AdapterRegistry`, upgrade `_filter_roles` to support custom role titles cleanly, wire `fetch_opportunities` live mode to run the rotating 6-ATS parallel engine when `ATS_DISCOVERY_ENABLED=true` (falling back cleanly to legacy curated+env behavior when `false`), harvest ATS URLs from non-ATS feeds, and expose `extract_profile_target_roles(profile)` and `get_last_ats_telemetry()`.
- [ ] **Step 3:** Update `scheduler/daily_dispatch.py` & `scheduler/workflow_optimizer.py`: pass the 17 `profile` target titles explicitly to `fetch_opportunities(..., limit=2000)`, and surface per-ATS telemetry in return JSON and daily workflow review report.
- [ ] **Step 4:** Add `discover` subcommand to `cli/main.py` with `--dry-run`/`--live`, `--mode sequential|random`, `--seed`, `--ats`, `--role`, `--boards`, `--sync-catalog`, `--new-only`, `--verify-links`, `--no-save-state`, `--json`.
- [ ] **Step 5:** Update `.github/workflows/daily_dispatch.yml` and `.env.example` with optional ATS rotation env vars and `workflow_dispatch` inputs.

---

### Task 5: Full Verification & Controlled Live Validation

- [ ] **Step 1:** Run `python -m pytest tests/test_ats_discovery.py tests/test_discovery.py tests/test_cli.py tests/test_dispatch.py` and full `python e2e_tests/runner.py --pytest` — confirm 100% pass rate with zero regressions.
- [ ] **Step 2:** Run controlled live discovery without sending email:
  `python cli/main.py discover --live --mode random --boards 10`
  and verify measured per-ATS telemetry across all 6 ATS platforms (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `personio`).
- [ ] **Step 3:** Update `docs/ATS_BOARD_DISCOVERY_RESEARCH.md` status note (pointing to the implemented solution) and commit cleanly on `main`.
