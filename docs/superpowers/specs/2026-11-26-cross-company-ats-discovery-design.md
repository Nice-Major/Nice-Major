# Cross-Company ATS Job Discovery Design Specification

**Date:** 2026-11-26
**Status:** Approved — Ready for Implementation
**Repository:** `Nice-Major/Nice-Major` (`C:\Users\user\Downloads\Career Development`)
**Builds on:** [`docs/ATS_BOARD_DISCOVERY_RESEARCH.md`](../../ATS_BOARD_DISCOVERY_RESEARCH.md)

---

## 1. Intent & Why

The candidate wants to discover freshly posted, verified jobs across many ATS-hosted job boards (Greenhouse, Lever, Ashby, and additional major ATS platforms) by specifying **only job titles and eligibility preferences**—never employer names.

Today, [`discovery/sources.py`](../../../discovery/sources.py) already queries Greenhouse, Lever, and Ashby public JSON endpoints, but only across 17 hardcoded seed boards in [`data/company-boards.json`](../../../data/company-boards.json) (9 Greenhouse, 8 Ashby, **0 Lever**). Because none of these ATS vendors provide a native cross-company search API, the workflow needs an internal, zero-cost discovery and rotation layer that automatically maintains a broad catalog of real company board identifiers and swaps through them—either **sequentially** (company after company) or **randomly**—filtering retrieved postings strictly against the candidate's configured titles and Nigeria-remote / visa-sponsorship / B2B eligibility criteria.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Zero company names required from the user:** Search is driven exclusively by configured role titles (`profile-data.json` / `CANONICAL_TARGET_ROLES` / CLI `--role`) and eligibility filters (`discovery/filters.py`).
2. **Broad multi-ATS coverage immediately (6 verified ATS platforms):** Support **Greenhouse**, **Lever** (US + EU), **Ashby**, **SmartRecruiters**, **Workable**, and **Personio** through a single pluggable ATS provider framework.
3. **Both Sequential and Random company rotation:** Support deterministic round-robin scanning (*one company after another*) AND fair seeded-random scanning (*random selection without repeating visited companies within a cycle*), selectable via configuration or CLI flag.
4. **Zero-cost, self-refreshing, rebuildable board registry:** Populate and refresh board slugs automatically from verified MIT-licensed open catalogs (supplemented by curated seeds and opportunistic URL harvesting), persisted in `output/state/` and safely rebuildable if GitHub Actions cache is evicted.
5. **Polite, resilient, and fast enough for daily 8:00 AM GitHub Actions:** Stay comfortably inside the 15-minute workflow timeout with bounded concurrency, per-provider politeness delays, exponential backoff on 404/empty boards, and circuit-breaking on `429` rate limits.
6. **Transparent observability:** Report per-ATS counts (`catalog_total`, `scanned`, `live_200`, `failed_404`, `rate_limited`, `title_matched`, `eligible`) in logs, CLI output, and the daily workflow review.
7. **Full backward compatibility:** Preserve existing curated boards, environment overrides, dry-run/offline determinism, opportunity deduplication (`output/state/opportunity_history.json`), link verification, ranking, tailoring, and all existing unit/E2E tests.

### Non-Goals
- **No paid or metered search/aggregator APIs** (no SerpAPI, TheirStack, Proxycurl, RapidAPI, or paid Google Jobs scrapers).
- **No reliance on `CCBot` / Common Crawl for Lever** (`jobs.lever.co/robots.txt` explicitly disallows `CCBot`).
- **No claim of exhaustive internet-wide coverage:** Public per-company ATS APIs have no vendor-published global employer directory; coverage is broad, measurable, and automatically growing, not literally 100% of every employer on earth.
- **No silent live email dispatch** from ad-hoc discovery runs or tests.

### Anti-Goals (Failure Modes Even If Code Runs)
- **Wasting daily run budget on dead slugs:** Retrying 404 or permanently empty boards every single day.
- **Starving boards under random mode:** Pure independent random draws that repeatedly hit the same companies while skipping others for weeks.
- **Exceeding GitHub Actions 15-minute timeout** or getting IP-blocked by hammering Lever or Workable without politeness controls.
- **Breaking offline/hermetic tests:** Any test in `pytest` making live network requests.
- **Polluting results with ineligible or duplicate jobs:** Bypassing `filter_opportunities`, country-restriction preservation, or `opportunity_history.json`.

---

## 3. Verified Empirical Facts & Constraints (2026-11-26)

All architectural choices below are grounded in live HTTP verification performed on **2026-11-26**:

1. **Public ATS Endpoints & Verified Schemas (Zero Auth, Python stdlib `urllib`):**
   - **Greenhouse:** `GET https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` — JSON `jobs[]`; `boards.greenhouse.io/robots.txt` only disallows `/embed/`.
   - **Lever:** `GET https://api.lever.co/v0/postings/{slug}?mode=json` (and `api.eu.lever.co` for `eu:{slug}`) — JSON array; `jobs.lever.co/robots.txt` disallows `CCBot` (`Disallow: /`) and specifies `User-agent: *` → `Allow: /`, `Crawl-delay: 1`.
   - **Ashby:** `GET https://api.ashbyhq.com/posting-api/job-board/{slug}` — JSON `jobs[]`; `jobs.ashbyhq.com/robots.txt` disallows `/meeting/`, `/b/`, `/api/` on the web host while providing the official public `api.ashbyhq.com/posting-api/job-board/{slug}` endpoint.
   - **SmartRecruiters:**
     - List endpoint: `GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100` → JSON `content[]` with `id`, `name` (title), `company.name`, `location` (`fullLocation`, `city`, `country`, `remote`, `hybrid`), `releasedDate`, `typeOfEmployment`, `ref` (detail API URL).
     - Detail endpoint (fetched **only** for title-matched postings to cut bandwidth >90%): `GET {ref}` → JSON with `postingUrl`, `applyUrl`, and `jobAd.sections` (`companyDescription`, `jobDescription`, `qualifications`, `additionalInformation`).
   - **Workable:** `GET https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true` → JSON `jobs[]` with `title`, `description`, `city`, `state`, `country`, `locations[]`, `telecommuting` (boolean remote indicator), `url`, `application_url`, `published_on`, `created_at`, `employment_type`. Known to rate-limit aggressive polling; requires conservative concurrency and a `429` circuit breaker.
   - **Personio:** `GET https://{slug}.jobs.personio.com/xml` → XML `<workzag-jobs><position>` containing `id`, `name`, `subcompany`, `office`, `department`, `employmentType`, `schedule`, `jobDescriptions/jobDescription`, `createdAt`, and optional `homeoffice` / remote markers. Strong EMEA/CET (UTC+1) employer base matching Lagos, Nigeria synchronous hours and EU relocation opportunities.
   - **Why Recruitee was excluded from v1:** Live probing of `https://{slug}.recruitee.com/api/offers/` failed TLS certificate verification (`unable to get local issuer certificate`) under Python's standard `urllib` on Windows due to incomplete server intermediate chains. Rather than weakening TLS verification or adding third-party TLS dependencies, **Personio** (6,434 verified EMEA boards, clean stdlib TLS HTTP 200) is included in v1, and Recruitee can be reconsidered later only if verified cleanly across both Linux and Windows.

2. **Verified MIT-Licensed Open Tenant Slug Catalogs (Zero Cost, Actively Maintained):**
   - **`kalil0321/ats-scrapers`** (MIT license, pushed `2026-11-26`, `ats-companies/*.csv`, canonical schema `name,slug,url`, per `SOURCES.md` rows added only after returning ≥1 live job):
     - `greenhouse.csv`: **7,363** boards
     - `ashby.csv`: **4,171** boards
     - `lever.csv`: **2,377** boards *(closes the Nov 17 Lever discovery gap without using CCBot)*
     - `smartrecruiters.csv`: **11,876** boards
     - `personio.csv`: **6,434** boards
     - `workable.csv`: **4,755** boards
   - **`Feashliaa/job-board-aggregator`** (MIT license, pushed `2026-11-25`, `data/*_companies.json`):
     - `greenhouse_companies.json`: **8,333** slugs
     - `lever_companies.json`: **4,368** slugs
     - `ashby_companies.json`: **3,161** slugs
   - Live 5-slug spot-checks against `Feashliaa` on 2026-11-26 returned HTTP 200 for 4/5 Greenhouse, 2/5 Lever, and 2/5 Ashby—proving both that direct live polling works and that stale/404 slug backoff is mandatory.

3. **Runtime & Platform Constraints:**
   - Python 3.11+ standard library only (`urllib`, `json`, `csv`, `xml.etree.ElementTree`, `concurrent.futures`, `random`, `hashlib`, `pathlib`) — no new required third-party packages.
   - GitHub Actions `daily_dispatch.yml` has a **15-minute** job timeout and caches `output/state/` (evictable cache, not durable storage).
   - Local Windows and Linux CI environments must both work identically.

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **A. Self-Refreshing Open Slug Registry + Direct Live ATS Rotation** | Merge MIT-licensed GitHub slug catalogs (`kalil0321/ats-scrapers` + `Feashliaa/job-board-aggregator`) + curated seeds + opportunistic feed URL harvesting into a persisted, rebuildable registry in `output/state/`, then rotate sequentially or randomly across 6 live ATS APIs directly. | 100% live employer data, clear MIT provenance, solves Lever cleanly, works inside 15-min GitHub Actions cap. Scans a bounded rotating slice per daily run rather than all ~37,000 boards at once. | **Selected by user (with 6-ATS broad coverage immediately)** |
| **B. Pre-Indexed Daily Open ATS Snapshots (`stapply.ai`)** | Download daily pre-scraped dataset (5.99M jobs / 95 ATS) and filter locally before verifying links. | Covers ~192k companies in one pass, but depends on a third-party scraper staying online/free, manifest reports `"license": null`, and data lags up to 24 hours. | Rejected |
| **C. Pure Common Crawl CDX + Public Feed Harvesting Only** | Zero dependency on community slug catalogs; rely solely on Common Crawl CDX and RSS URL extraction. | Self-contained, but Common Crawl frequently returns 503/504 timeouts on broad ATS queries and Lever coverage stays near-zero due to `CCBot` blocking. | Rejected as primary (kept only as optional future fallback) |

---

## 5. System Design

### 5.1 High-Level Pipeline Flow

```text
[MIT Slug Catalogs (7d refresh)] + [data/company-boards.json] + [Env Overrides] + [Harvested Feed URLs]
                                         │
                                         ▼
              ┌─────────────────────────────────────────────────────┐
              │   Board Registry (output/state/ats_board_registry)  │
              │  • Per-provider normalized board records            │
              │  • Health status (unverified/active/empty/failed)   │
              │  • Backoff timestamps (next_due_at)                 │
              │  • Fair rotation state (sequential cursor OR        │
              │    seeded cycle-shuffle queue)                      │
              └──────────────────────────┬──────────────────────────┘
                                         │ Select due batch (per provider)
                                         ▼
              ┌─────────────────────────────────────────────────────┐
              │   Pluggable 6-ATS Live Fetch Engine                 │
              │   Greenhouse | Lever | Ashby | SmartRecruiters |    │
              │   Workable   | Personio                             │
              │  • Per-provider concurrency, pacing & time budget   │
              │  • SmartRecruiters 2-step detail fetch on matches   │
              │  • 429 circuit breaker & 404/empty status updates   │
              └──────────────────────────┬──────────────────────────┘
                                         │ Title-filtered JobOpportunity[]
                                         ▼
         Existing Pipeline: normalize -> deduplicate -> filter_opportunities
         (Nigeria remote / visa / disqualifiers) -> opportunity_history
         -> verify_opportunities -> evaluate_job -> tailor & dispatch
```

### 5.2 Board Registry Schema & Persistence (`discovery/board_registry.py`)

Stored at `output/state/ats_board_registry.json` (already cached by `.github/workflows/daily_dispatch.yml` under `output/state/`), written atomically via `.tmp` + `replace()` (same pattern as `scheduler/opportunity_history.py`).

- **Top-level structure:**
  - `schema_version`: `1`
  - `catalog_last_synced_at`: per-provider ISO UTC timestamp map (prevents re-downloading GitHub catalogs more than once every 7 days unless forced or empty)
  - `providers`: map keyed by `provider_id` (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `personio`), each containing:
    - `rotation`:
      - `sequential_cursor`: integer index into sorted board slug list
      - `random_cycle_seed`: string/int seed for the current cycle
      - `random_cycle_order` OR `random_visited_slugs`: tracks which slugs have already been scanned in the current random cycle so every due board is visited once before a new cycle starts
      - `cycle_number`: integer incremented each time a full pass completes
    - `boards`: dict keyed by normalized canonical `slug` (casefolded for dedup, preserving API-required casing e.g. SmartRecruiters `01Systems` via a `slug` field):
      - `slug`: canonical API identifier (e.g., `"gitlab"`, `"eu:company"`, `"01Systems"`)
      - `company`: display name
      - `sources`: list of provenance tags (`curated`, `env`, `kalil_csv`, `feashliaa_json`, `feed_url`)
      - `status`: `"unverified" | "active" | "empty" | "failed" | "archived"`
      - `consecutive_failures`: int
      - `last_http_status`: int
      - `job_count`: int (total postings seen on last successful fetch)
      - `match_count`: int (role-title matched postings seen on last successful fetch)
      - `eligible_count`: int (post-`filter_opportunities` Nigeria-remote / visa-eligible matches seen on last successful fetch)
      - `discovered_at`, `last_checked_at`, `next_due_at`: ISO UTC date/timestamps

- **Rebuildability Guarantee:**
  - If `ats_board_registry.json` is missing or corrupted (e.g., GitHub Actions cache eviction), the registry loads `data/company-boards.json` + env vars immediately and triggers a catalog sync from the configured MIT GitHub raw URLs.
  - If GitHub raw fetches fail due to transient network error, the pipeline degrades gracefully to curated seeds + any existing registry entries without crashing.
  - Strictly offline/dry-run runs **never** hit GitHub or ATS APIs.

- **Opportunistic URL Harvesting (Self-Growing Bonus):**
  - Whenever other adapters (`remoteok`, `weworkremotely`, `jobicy`, `remotive`, `arbeitnow`, `rss_feed`) return job URLs pointing to `boards.greenhouse.io/{slug}`, `job-boards.greenhouse.io/{slug}`, `jobs.lever.co/{slug}`, `jobs.eu.lever.co/{slug}`, `jobs.ashbyhq.com/{slug}`, `jobs.smartrecruiters.com/{slug}`, `apply.workable.com/{slug}`, or `{slug}.jobs.personio.com`, the registry extracts and registers the board slug with provenance `feed_url` (validating against reserved path blocklists like `embed`, `js`, `css`, `api`, `assets`, `search`, `j`).

### 5.3 Catalog Sync Sources (`discovery/catalog_sync.py`)

Each provider maps to verified MIT-licensed raw URLs:
- **Greenhouse:** `kalil0321/ats-scrapers` `greenhouse.csv` (primary, pre-validated live) + `Feashliaa/job-board-aggregator` `greenhouse_companies.json` (secondary merge).
- **Lever:** `kalil0321/ats-scrapers` `lever.csv` (primary) + `Feashliaa/job-board-aggregator` `lever_companies.json` (secondary merge).
- **Ashby:** `kalil0321/ats-scrapers` `ashby.csv` (primary) + `Feashliaa/job-board-aggregator` `ashby_companies.json` (secondary merge).
- **SmartRecruiters:** `kalil0321/ats-scrapers` `smartrecruiters.csv`.
- **Workable:** `kalil0321/ats-scrapers` `workable.csv`.
- **Personio:** `kalil0321/ats-scrapers` `personio.csv`.

Validation rules on ingestion:
- Reject slugs that fail strict safe regex (`[A-Za-z0-9._-]+`, plus optional `eu:` prefix for Lever), exceed 100 chars, or match reserved non-company path segments (`embed`, `api`, `assets`, `static`, `search`, `jobs`, `careers`, `j`, `meeting`, `b`).
- Preserve exact slug casing where ATS APIs are case-sensitive (SmartRecruiters), while deduplicating case-insensitively per provider.
- Tag curated boards from `data/company-boards.json` and env-var boards so they retain bootstrap priority.

### 5.4 Fair Rotation, Backoff & Prioritization

1. **Eligibility ("Due") Check:**
   - A board is due if `status != "archived"` AND (`next_due_at` is empty OR `now >= next_due_at`).
2. **Batch Composition (per provider, size `N`, default `40`):**
   - **Priority pool qualification *(Design call)*:** A board qualifies for the priority pool if it is tagged `curated`/`env` OR has yielded **`eligible_count > 0`** (post-`filter_opportunities` Nigeria-remote / visa-eligible postings, **not** raw `match_count` alone—preventing US-only onsite companies from monopolizing the daily priority slice).
   - **Priority slice (up to 20% of `N`, e.g., ≤8 boards) *(Design call)*:** Selected from due priority boards ordered **LRU by `last_checked_at` (oldest-checked first, unverified first)** so curated boards and newly discovered high-yield boards rotate fairly instead of letting one set starve the other. Priority boards become due again after **24h** (bypassing the full catalog cycle).
   - **Exploration slice (remaining ≥80% of `N`):** Selected from all other due boards using the active traversal mode:
     - **`sequential` mode:** Starting from `sequential_cursor`, scan forward in deterministic sorted order picking due boards.
     - **`random` mode:** Maintain a cycle-level shuffled exploration queue (seeded deterministically by `YYYY-MM-DD + provider + cycle_number` in automated runs, or user-supplied `--seed` / fresh seed in ad-hoc CLI runs). Pop due boards without replacement until the cycle exhausts, then start a new cycle with a new seed—guaranteeing true random variety across companies **without starvation or short-term repeats**.
   - **Mid-Batch Cutoff Cursor Atomicity *(Design call)*:** If a provider stops mid-batch due to its wall-clock cap or a `429` circuit breaker, `sequential_cursor` and `random_visited_slugs` advance **only past boards actually attempted**. Unattempted boards remain eligible for the very next run so no company is silently skipped.
3. **Health Backoff Rules (applied immediately after each live HTTP response):**
   - **HTTP 200 with ≥1 jobs (`active`):**
     - If priority board (`curated`/`env` or `eligible_count > 0`): `status = "active"`, `consecutive_failures = 0`, `next_due_at = now + 24h`.
     - If non-priority `active` board (`eligible_count == 0`): `status = "active"`, `consecutive_failures = 0`, `next_due_at = now + 7 days` (and relies on normal sequential/random cycle return so it is not re-hit every day).
   - **HTTP 200 with 0 jobs (`empty`):** `status = "empty"`, `consecutive_failures = 0`, `next_due_at = now + 7 days`.
   - **HTTP 404 / 410 (board removed/invalid):** `consecutive_failures += 1`; cooldown `7d` (1st) → `30d` (2nd) → `status = "archived"` (3rd, excluded from future scans unless manually reset).
   - **HTTP 429 (rate limited):** Do **not** increment permanent failure counter; set short `next_due_at = now + 24h`, and trip the **per-provider circuit breaker** for the remainder of the current run so we immediately stop hitting that provider politely.
   - **HTTP 5xx / timeout / connection error:** Transient retry cooldown `next_due_at = now + 1 day` (`consecutive_failures += 1`; archived only after 5 consecutive non-429 failures).

### 5.5 Pluggable 6-ATS Provider Layer (`discovery/ats_providers.py` + `discovery/sources.py`)

**Outer Cross-Provider Concurrency *(Design call)*:** During live discovery, the 6 ATS providers execute **concurrently in parallel** (one bounded worker pool per ATS provider), keeping the entire 6-ATS discovery phase to **≤90 seconds wall-clock** instead of ~6 minutes sequential—preserving huge headroom inside the 15-minute GitHub Actions timeout.

Each ATS provider implements a uniform parser and politeness profile:

| Provider (`source_id`) | Endpoint | Max Workers | Min Delay / Request | Per-Provider Wall-Clock Cap | Special Parsing Rules |
|---|---|---|---|---|---|
| `greenhouse` | `boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` | 4 | 0.15s | 60s | Existing parser preserved |
| `lever` | `api[.eu].lever.co/v0/postings/{slug}?mode=json` | 1 | 1.0s (`robots.txt`) | 90s *(Design call)* | Preserve `workplaceType == "remote"` + `country` restriction (`c8f9c60`); convert ms epoch `createdAt` to `YYYY-MM-DD`. **EU host handling *(Design call)*:** detect `jobs.eu.lever.co` from `lever.csv`'s `url` column at catalog sync time (`eu:{slug}`, zero extra HTTP calls); for bare `unverified` slugs (e.g., from `Feashliaa`), do a one-time fallback check against `api.eu.lever.co` on first `404` and re-key to `eu:{slug}` on HTTP 200 |
| `ashby` | `api.ashbyhq.com/posting-api/job-board/{slug}` | 4 | 0.15s | 60s | Existing parser + `isRemote`, `address`/location normalization |
| `smartrecruiters` | List: `api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset=...`; Detail: `{ref}` (title-matched only) | 4 | 0.15s | 60s | **Pagination *(Design call)*:** fetch up to **3 pages** (`offset=0, 100, 200`, max 300 postings/company), stopping early when `offset + limit >= totalFound` or wall-clock cap nears. Filter titles on list response first; fetch detail `ref` (capped at ≤15 detail fetches/board) to populate `description` from `jobAd.sections` and `url` from `postingUrl`; preserve `location.remote` + `location.country` |
| `workable` | `apply.workable.com/api/v1/widget/accounts/{slug}?details=true` | 2 | 0.5s | 60s | Parse `telecommuting` + `country`/`city` so US-only/country-locked remote jobs are preserved for `discovery/filters.py`; strict `429` circuit breaker |
| `personio` | `https://{slug}.jobs.personio.com/xml` | 4 | 0.15s | 60s | XML parse `<workzag-jobs><position>`; strip HTML from `<jobDescriptions>`, construct canonical URL `https://{slug}.jobs.personio.com/job/{id}`, preserve `office` + remote/homeoffice cues |

- **Default Target Roles Source of Truth *(Design call)*:**
  - `scheduler/daily_dispatch.py` and `cli discover` extract the candidate's **17 target titles** from `profile.role_categories.*.targetTitles` in [`data/profile-data.json`](../../../data/profile-data.json) (falling back to `CANONICAL_TARGET_ROLES` only if empty) and pass them explicitly as `query_roles` to `fetch_opportunities(...)`.
  - `fetch_opportunities(query_roles=None)` preserves its existing unfiltered behavior for backward compatibility with existing callers/tests.
- **Role Filtering Upgrade (`_filter_roles`):**
  - Keep existing role keyword matching (`devops`, `devsecops`, `platform`, `sre`, `cloud`, `system`, `infrastructure`, `administrator`, `linux`, `support`, `specialist`) AND ensure arbitrary custom `--role` titles passed by the user (e.g., `"AI Fellow"`, `"Kubernetes Engineer"`, `"Security Engineer"`) match cleanly via normalized phrase + token matching without silently falling back to unrelated keywords.
- **Pre-Filter Limit & Eligibility Flow *(Design call)*:**
  - `scheduler/daily_dispatch.py` raises its live fetch cap from `500` to `2000` (and ATS adapters compute post-`filter_opportunities` `eligible_count` per board when updating registry priority), so onsite/US-only title matches across 240 ATS boards cannot silently truncate Nigeria-eligible remote postings before `filter_opportunities()` runs.
- **Employer Diversity Interleaving:**
  - Continue interleaving results round-robin across boards and across providers so one large company (e.g., 50 matching roles at GitLab) never fills the candidate's entire digest before other companies and ATS providers contribute.

### 5.6 Configuration, CLI, and GitHub Actions Integration

1. **Zero-Config Defaults & Rollback Kill-Switch (works out of the box with no new secrets required):**
   - `ATS_DISCOVERY_ENABLED=true` — **Kill-switch behavior *(Design call)*:** when set to `false`, safely reverts to legacy pre-change behavior (`greenhouse`/`lever`/`ashby` scan only `data/company-boards.json` + env vars; `smartrecruiters`/`workable`/`personio` scan only explicit env-var slugs, otherwise return empty).
   - `ATS_PROVIDERS=greenhouse,lever,ashby,smartrecruiters,workable,personio`
   - `ATS_ROTATION_MODE=sequential` *(set to `random` for seeded random exploration)*
   - `ATS_BOARDS_PER_PROVIDER=40` *(up to 240 live companies per daily run across 6 ATS platforms, running in ≤90s wall-clock concurrently)*
   - `ATS_CATALOG_SYNC_DAYS=7`
   - `ATS_REGISTRY_PATH=output/state/ats_board_registry.json`

2. **New CLI Subcommand: `discover` (`cli/main.py`):**
   - Lets the user run cross-company ATS searches directly by job title & filters without waiting for 8:00 AM and without sending email:
     ```powershell
     python cli/main.py discover --live --mode random --role "Cloud Solutions Architect" "DevOps Engineer" --ats greenhouse,lever,ashby,smartrecruiters,workable,personio --boards 25
     ```
   - Supports `--dry-run` (default), `--live`, `--mode sequential|random`, `--seed`, `--ats`, `--role` (repeatable), `--boards` (per-ATS batch cap), `--sync-catalog` (force catalog refresh), `--new-only` (opt-in suppression via `opportunity_history.json`), `--verify-links` (opt-in secondary HTTP page checks), `--json`, and `--no-save-state` (for one-off experiments without advancing the daily cursor).
   - **Pipeline contract *(Design call)*:**
     - Under `--live`: runs ATS fetch → `filter_opportunities` → scores with `evaluate_job(profile, ...)` as an informational fit score (**never dropping** 0-score matches when custom `--role` titles are supplied). Does **not** suppress `opportunity_history.json` unless `--new-only` is passed, and does **not** fire unthrottled secondary `verify_opportunities` HTTP GETs against freshly fetched official ATS API postings unless `--verify-links` is passed.
     - Under default `--dry-run` (zero network): previews the local registry's exact planned board batch per ATS for the chosen `--mode` + `--boards` alongside deterministic offline synthetic matches.
   - Prints a concise per-ATS telemetry table (`catalog`, `scanned`, `live_200`, `404/err`, `title_matched`, `eligible`) plus top ranked postings.

3. **Daily Workflow Integration (`scheduler/daily_dispatch.py` & `.github/workflows/daily_dispatch.yml`):**
   - `daily_dispatch.py` automatically uses the rotating registry across all 6 ATS providers in live mode (synthetic fallback untouched in dry-run/offline mode), records per-ATS discovery telemetry into the daily audit report, and saves updated cursors/health status into `output/state/ats_board_registry.json` (which `actions/cache@v4` already persists between runs).
   - Add optional `workflow_dispatch` inputs in `daily_dispatch.yml` for `ats_rotation_mode` (`sequential` / `random`) and `ats_boards_per_provider` while keeping scheduled 8:00 AM WAT runs zero-touch.

---

## 6. What Is Left to the Builder

The implementation planner and builder have discretion over:
- Exact internal helper decomposition across `discovery/board_registry.py`, `discovery/catalog_sync.py`, `discovery/ats_providers.py`, and `discovery/sources.py`.
- Exact XML/HTML sanitization helpers for Personio and SmartRecruiters descriptions (reusing existing `ingestion.text_utils` / `html.unescape` patterns).
- Exact CLI table formatting and summary schema fields for `discover --json`.
- Exact unit test fixture structure and mock HTTP transport helpers.
- Whether `data/company-boards.json` schema adds empty bootstrap arrays for `smartrecruiters`, `workable`, and `personio` (kept backward-compatible with `load_curated_board_entries`).

---

## 7. Verification & Acceptance Criteria

1. **Hermetic Unit & Integration Tests (`pytest`, zero network):**
   - Slug extraction, validation, reserved-route rejection, and case-preserving deduplication across all 6 providers.
   - Catalog sync parsing for both CSV (`kalil0321/ats-scrapers`) and JSON (`Feashliaa/job-board-aggregator`) formats, plus graceful fallback on network failure.
   - Registry atomic persistence, corruption recovery, and cache-eviction rebuild.
   - Fair rotation proofs: sequential cursor advances across runs and wraps; seeded-random visits every due board once per cycle without duplicates or starvation; `--no-save-state` leaves cursor untouched.
   - Backoff & circuit breaker proofs: 404 → 7d/30d/archived, 0-job → 7d, 429 → short cooldown + immediate per-provider stop.
   - All 6 ATS parsers (Greenhouse, Lever US/EU + country restriction, Ashby, SmartRecruiters 2-step list+detail, Workable `telecommuting` + country, Personio XML + homeoffice).
   - Strict enforcement of per-provider board cap and wall-clock time cap.
   - Zero regressions across all existing unit and 193 E2E tests.
2. **Controlled Live Validation Run (No Email Sent):**
   - Execute `python cli/main.py discover --live --mode random --boards 10` (60 live boards across all 6 ATS platforms) and report exact measured per-ATS counts (`catalog_total`, `scanned`, `live_200`, `404/err`, `title_matched`, `eligible`) and any observed coverage or rate-limit gaps.
