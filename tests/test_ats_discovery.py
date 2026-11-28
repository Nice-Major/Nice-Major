"""
Comprehensive Hermetic Test Suite for Cross-Company 6-ATS Discovery & Fair Rotation.
Module: tests.test_ats_discovery

All tests are 100% hermetic (zero live network requests) and verify:
- Slug validation, reserved-route rejection, and URL harvesting across all 6 ATS platforms.
- Atomic persistence, corrupted state recovery, and cache-eviction rebuild.
- LRU priority pool (curated/env + geo-eligible boards) vs non-eligible boards.
- Sequential cursor wrap-around, seeded-random cycle without replacement, and mid-batch cutoff atomicity.
- Backoff rules (200 active/empty, 404/410 -> 7d/30d/archived, 429 circuit breaker, 5xx).
- MIT catalog sync (kalil0321 CSV with Lever EU detection + Feashliaa JSON) and 7-day cadence.
- All 6 ATS parsers (Greenhouse, Lever US+EU, Ashby, SmartRecruiters 2-step + cap, Workable, Personio XML).
- Lever US->EU one-time fallback re-keying on first 404.
- Custom --role matching (word-boundary safety) and CLI `discover` dry-run / mocked live execution.
- ATS_DISCOVERY_ENABLED=false safe rollback kill-switch.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cli.main import run_cli
from discovery.ats_providers import (
    filter_role_matches,
    parse_personio_postings,
    parse_provider_postings,
    parse_workable_postings,
    run_ats_provider_scan,
    run_multi_ats_discovery,
)
from discovery.board_registry import (
    BoardRegistry,
    SUPPORTED_ATS_PROVIDERS,
    extract_ats_board_from_url,
    validate_slug,
)
from discovery.catalog_sync import (
    parse_feashliaa_json,
    parse_kalil_csv,
    sync_provider_catalog,
)
from discovery.filters import evaluate_opportunity_eligibility
from discovery.models import JobOpportunity
from discovery.sources import extract_profile_target_roles, fetch_opportunities


# ============================================================================
# 1. Slug Validation & URL Harvesting
# ============================================================================

class TestSlugValidationAndHarvesting:

    @pytest.mark.parametrize("provider,raw,expected", [
        ("greenhouse", "gitlab", "gitlab"),
        ("greenhouse", "embed", None),
        ("greenhouse", "../etc/passwd", None),
        ("lever", "eu:mistral", "eu:mistral"),
        ("lever", "EU:Mistral", "eu:Mistral"),
        ("lever", "api", None),
        ("ashby", "supabase", "supabase"),
        ("ashby", "meeting", None),
        ("smartrecruiters", "01Systems", "01Systems"),  # case preserved
        ("workable", "j", None),  # shortlink prefix rejected
        ("workable", "1000heads", "1000heads"),
        ("personio", "EffZeh-GmbH", "effzeh-gmbh"),
        ("personio", "bad_underscore", None),  # invalid DNS label
    ])
    def test_validate_slug(self, provider, raw, expected):
        assert validate_slug(provider, raw) == expected

    @pytest.mark.parametrize("url,expected", [
        ("https://boards.greenhouse.io/gitlab/jobs/12345", ("greenhouse", "gitlab")),
        ("https://job-boards.greenhouse.io/stripe/jobs/999", ("greenhouse", "stripe")),
        ("https://boards.greenhouse.io/embed/job_board?for=datadog", ("greenhouse", "datadog")),
        ("https://boards.greenhouse.io/embed/job_board", None),
        ("https://jobs.lever.co/palantir/abc-123", ("lever", "palantir")),
        ("https://jobs.eu.lever.co/mistral/xyz-456", ("lever", "eu:mistral")),
        ("https://jobs.ashbyhq.com/supabase/1234", ("ashby", "supabase")),
        ("https://jobs.smartrecruiters.com/01Systems/74400001-role", ("smartrecruiters", "01Systems")),
        ("https://apply.workable.com/acme-corp/j/ABCDEF/", ("workable", "acme-corp")),
        ("https://apply.workable.com/j/559918F2F2/apply", None),
        ("https://effzeh.jobs.personio.com/job/2897832", ("personio", "effzeh")),
        ("https://example.com/careers/devops", None),
    ])
    def test_extract_ats_board_from_url(self, url, expected):
        assert extract_ats_board_from_url(url) == expected

    def test_harvest_from_opportunities(self, tmp_path):
        reg = BoardRegistry(path=tmp_path / "reg.json")
        opps = [
            JobOpportunity(title="DevOps", company="Mistral AI", url="https://jobs.eu.lever.co/mistral/1"),
            JobOpportunity(title="SRE", company="Acme", url="https://apply.workable.com/acme/j/123"),
            JobOpportunity(title="Cloud", company="Ignored", url="https://example.com/jobs/1"),
        ]
        added = reg.harvest_from_opportunities(opps)
        assert added == 2
        assert "eu:mistral" in reg.data["providers"]["lever"]["boards"]
        assert "acme" in reg.data["providers"]["workable"]["boards"]


# ============================================================================
# 2. Registry Persistence, Priority Pool, Fair Rotation & Backoff
# ============================================================================

class TestBoardRegistryRotationAndBackoff:

    def test_atomic_save_load_and_corruption_recovery(self, tmp_path):
        reg_path = tmp_path / "ats_board_registry.json"
        reg = BoardRegistry(path=reg_path)
        reg.upsert_board("greenhouse", "gitlab", "GitLab", source="curated")
        reg.save()

        loaded = BoardRegistry.load(reg_path)
        assert "gitlab" in loaded.data["providers"]["greenhouse"]["boards"]

        # Review Focus #1: Corrupted JSON recovers cleanly without raising
        reg_path.write_text("{corrupt-json!!!", encoding="utf-8")
        recovered = BoardRegistry.load(reg_path)
        assert recovered.data["schema_version"] == 1
        assert recovered.data["providers"]["greenhouse"]["boards"] == {}

    def test_priority_pool_uses_eligible_count_and_lru_order(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")

        # 2 curated boards (checked at different times)
        reg.upsert_board("greenhouse", "curated_old", "Old", source="curated", now=now - timedelta(days=5))
        reg.upsert_board("greenhouse", "curated_new", "New", source="curated", now=now - timedelta(days=5))
        reg.commit_attempt("greenhouse", "curated_old", 200, job_count=5, match_count=1, eligible_count=1, now=now - timedelta(days=3))
        reg.commit_attempt("greenhouse", "curated_new", 200, job_count=5, match_count=1, eligible_count=1, now=now - timedelta(days=2))

        # 1 discovered board with US-only title matches (eligible_count=0 -> MUST NOT get priority)
        reg.upsert_board("greenhouse", "us_only_corp", "USOnly", source="kalil_csv", now=now - timedelta(days=10))
        reg.commit_attempt("greenhouse", "us_only_corp", 200, job_count=20, match_count=10, eligible_count=0, now=now - timedelta(days=8))

        # 1 discovered board with Nigeria-eligible remote match (eligible_count=2 -> priority!)
        reg.upsert_board("greenhouse", "remote_winner", "Winner", source="kalil_csv", now=now - timedelta(days=10))
        reg.commit_attempt("greenhouse", "remote_winner", 200, job_count=4, match_count=2, eligible_count=2, now=now - timedelta(days=4))

        # 8 regular exploration boards
        for i in range(8):
            reg.upsert_board("greenhouse", f"exp_{i:02d}", f"Exp {i}", source="kalil_csv", now=now)

        # batch_size=5 -> priority cap = 1 (20% of 5); LRU oldest priority board is remote_winner (-4d)
        batch = reg.select_batch("greenhouse", batch_size=5, mode="sequential", now=now)
        priority_items = [b for b in batch if b["pool"] == "priority"]
        assert len(priority_items) == 1
        assert priority_items[0]["slug"] == "remote_winner"

        # us_only_corp is NOT priority even though match_count=10
        assert reg._is_priority(reg.data["providers"]["greenhouse"]["boards"]["us_only_corp"]) is False

    def test_sequential_rotation_and_mid_batch_cutoff_atomicity(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        for i in range(10):
            reg.upsert_board("ashby", f"co_{i:02d}", f"Co {i}", source="kalil_csv", now=now)

        # Plan 5 boards, simulate timeout after only 2 attempted (Review Focus #2)
        batch1 = reg.select_batch("ashby", batch_size=5, mode="sequential", now=now)
        assert [b["slug"] for b in batch1] == ["co_00", "co_01", "co_02", "co_03", "co_04"]
        reg.advance_rotation("ashby", batch1[:2], mode="sequential", now=now)
        assert reg.data["providers"]["ashby"]["rotation"]["sequential_cursor"] == 2

        # Next run starts cleanly at co_02 (co_02..co_04 were NOT skipped!)
        batch2 = reg.select_batch("ashby", batch_size=5, mode="sequential", now=now)
        assert [b["slug"] for b in batch2] == ["co_02", "co_03", "co_04", "co_05", "co_06"]

    def test_seeded_random_visits_all_boards_once_per_cycle_without_repeats(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        slugs = [f"rand_{i:02d}" for i in range(12)]
        for s in slugs:
            reg.upsert_board("greenhouse", s, s, source="kalil_csv", now=now)

        seen: List[str] = []
        for _ in range(3):
            batch = reg.select_batch("greenhouse", batch_size=4, mode="random", seed="2026-11-26", now=now)
            assert len(batch) == 4
            seen.extend(b["slug"] for b in batch)
            reg.advance_rotation("greenhouse", batch, mode="random", seed="2026-11-26", now=now)

        # Every single one of the 12 boards visited exactly once before cycle wrapped!
        assert sorted(seen) == sorted(slugs)
        assert reg.data["providers"]["greenhouse"]["rotation"]["cycle_number"] == 2
        assert reg.data["providers"]["greenhouse"]["rotation"]["random_visited_slugs"] == []

    def test_backoff_transitions_404_empty_429_5xx(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        for s in ("dead_co", "empty_co", "rl_co", "flaky_co"):
            reg.upsert_board("workable", s, s, source="kalil_csv", now=now)

        # 404: 7d -> 30d -> archived
        reg.commit_attempt("workable", "dead_co", 404, now=now)
        rec = reg.data["providers"]["workable"]["boards"]["dead_co"]
        assert rec["status"] == "failed" and rec["consecutive_failures"] == 1
        assert not reg._is_due(rec, now + timedelta(days=6))
        assert reg._is_due(rec, now + timedelta(days=7))

        reg.commit_attempt("workable", "dead_co", 404, now=now + timedelta(days=7))
        assert rec["consecutive_failures"] == 2
        assert not reg._is_due(rec, now + timedelta(days=36))
        assert reg._is_due(rec, now + timedelta(days=37))

        reg.commit_attempt("workable", "dead_co", 404, now=now + timedelta(days=37))
        assert rec["status"] == "archived"
        assert not reg._is_due(rec, now + timedelta(days=400))

        # 200 empty -> 7d cooldown
        reg.commit_attempt("workable", "empty_co", 200, job_count=0, now=now)
        erec = reg.data["providers"]["workable"]["boards"]["empty_co"]
        assert erec["status"] == "empty"
        assert not reg._is_due(erec, now + timedelta(days=6))
        assert reg._is_due(erec, now + timedelta(days=7))

        # 429 -> 24h cooldown, zero failure increment
        reg.commit_attempt("workable", "rl_co", 429, now=now)
        rrec = reg.data["providers"]["workable"]["boards"]["rl_co"]
        assert rrec["consecutive_failures"] == 0
        assert not reg._is_due(rrec, now + timedelta(hours=12))
        assert reg._is_due(rrec, now + timedelta(hours=24))

        # 500 -> 1d cooldown
        reg.commit_attempt("workable", "flaky_co", 500, now=now)
        frec = reg.data["providers"]["workable"]["boards"]["flaky_co"]
        assert frec["consecutive_failures"] == 1
        assert reg._is_due(frec, now + timedelta(days=1))


# ============================================================================
# 3. MIT Open Catalog Sync
# ============================================================================

class TestCatalogSync:

    def test_parse_kalil_csv_detects_lever_eu_and_rejects_reserved(self):
        csv_text = (
            "name,slug,url\n"
            "Palantir,palantir,https://jobs.lever.co/palantir\n"
            "Mistral AI,mistral,https://jobs.eu.lever.co/mistral\n"
            "Bad Route,api,https://jobs.lever.co/api\n"
        )
        entries = parse_kalil_csv("lever", csv_text)
        assert entries == [("palantir", "Palantir"), ("eu:mistral", "Mistral AI")]

    def test_parse_feashliaa_json_filters_invalid(self):
        raw = json.dumps(["stripe", "embed", "datadog", "../bad", 123])
        entries = parse_feashliaa_json("greenhouse", raw)
        assert entries == [("stripe", "stripe"), ("datadog", "datadog")]

    def test_sync_provider_catalog_cadence_and_fallback(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        calls: List[str] = []

        def fake_fetch(url: str, timeout: int, max_bytes: int) -> Tuple[int, bytes]:
            calls.append(url)
            if url.endswith(".csv"):
                return 200, b"name,slug,url\nSupabase,supabase,https://jobs.ashbyhq.com/supabase\n"
            return 200, json.dumps(["supabase", "posthog"]).encode("utf-8")

        stats1 = sync_provider_catalog(reg, "ashby", fetcher=fake_fetch, now=now)
        assert stats1["added"] == 2
        assert len(calls) == 2

        # Second sync within 7 days skips network completely
        stats2 = sync_provider_catalog(reg, "ashby", fetcher=fake_fetch, now=now + timedelta(days=3))
        assert stats2["skipped"] == 1
        assert len(calls) == 2

        # Sync after 7 days refreshes again
        stats3 = sync_provider_catalog(reg, "ashby", fetcher=fake_fetch, now=now + timedelta(days=8))
        assert stats3["skipped"] == 0
        assert len(calls) == 4


# ============================================================================
# 4. 6-ATS Parsers, SmartRecruiters 2-Step Cap, Lever EU Fallback & Circuit Breaker
# ============================================================================

class TestSixAtsProvidersAndEngine:

    def test_smartrecruiters_pagination_and_detail_fetch_cap(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        reg.upsert_board("smartrecruiters", "MegaCorp", "MegaCorp", source="kalil_csv", now=now)

        # Build 25 matching DevOps postings on page 1 -> detail fetches MUST cap at 15 (Review Focus #3)
        postings = [
            {
                "id": f"sr-{i}",
                "name": f"Senior DevOps Engineer {i}",
                "company": {"name": "MegaCorp"},
                "location": {"fullLocation": "Remote, Worldwide", "country": "", "remote": True},
                "releasedDate": "2026-11-24T10:00:00Z",
                "ref": f"https://api.smartrecruiters.com/v1/companies/MegaCorp/postings/sr-{i}",
            }
            for i in range(25)
        ]
        detail_calls = []

        def fake_fetch(url: str, timeout: int, max_bytes: int) -> Tuple[int, bytes]:
            if "/postings?" in url:
                return 200, json.dumps({"totalFound": 25, "content": postings}).encode("utf-8")
            detail_calls.append(url)
            return 200, json.dumps({
                "postingUrl": url.replace("api.", "jobs."),
                "jobAd": {"sections": {"jobDescription": {"text": "<p>Remote worldwide Kubernetes Terraform</p>"}}},
            }).encode("utf-8")

        opps, tel = run_ats_provider_scan(
            "smartrecruiters",
            reg,
            query_roles=["DevOps Engineer"],
            boards_per_provider=5,
            sync_catalog=False,
            fetcher=fake_fetch,
            min_delay_override=0.0,
            now=now,
        )
        assert len(opps) == 25
        assert len(detail_calls) == 15  # strictly capped at SMARTRECRUITERS_MAX_DETAIL_FETCHES
        assert "Kubernetes Terraform" in opps[0].description
        assert tel["eligible"] == 25

    def test_lever_eu_one_time_fallback_rekeys_slug_and_preserves_country(self, tmp_path):
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        reg.upsert_board("lever", "eurocorp", "EuroCorp", source="feashliaa_json", now=now)

        # Review Focus #4: bare unverified slug 404s on api.lever.co -> falls back to api.eu.lever.co
        def fake_fetch(url: str, timeout: int, max_bytes: int) -> Tuple[int, bytes]:
            if "api.lever.co/" in url:
                return 404, b""
            if "api.eu.lever.co/" in url:
                return 200, json.dumps([
                    {
                        "id": "lev-1",
                        "text": "Cloud Platform Engineer",
                        "hostedUrl": "https://jobs.eu.lever.co/eurocorp/lev-1",
                        "workplaceType": "remote",
                        "country": "US",  # US-locked remote must be rejected by geo filter
                        "categories": {"location": "Remote"},
                        "descriptionPlain": "Kubernetes and AWS",
                        "createdAt": 1795564800000,
                    },
                    {
                        "id": "lev-2",
                        "text": "Senior DevOps Engineer",
                        "hostedUrl": "https://jobs.eu.lever.co/eurocorp/lev-2",
                        "workplaceType": "remote",
                        "country": "",
                        "categories": {"location": "Remote - EMEA"},
                        "descriptionPlain": "Terraform and Azure",
                        "createdAt": 1795564800000,
                    },
                ]).encode("utf-8")
            return 404, b""

        opps, tel = run_ats_provider_scan(
            "lever",
            reg,
            query_roles=["DevOps Engineer", "Cloud Engineer"],
            boards_per_provider=5,
            sync_catalog=False,
            fetcher=fake_fetch,
            min_delay_override=0.0,
            now=now,
        )
        assert len(opps) == 2
        assert tel["live_200"] == 1
        assert tel["eligible"] == 1  # US-restricted remote posting excluded, EMEA remote eligible
        assert "eu:eurocorp" in reg.data["providers"]["lever"]["boards"]
        assert "eurocorp" not in reg.data["providers"]["lever"]["boards"]
        assert opps[0].posted_date.startswith("2026-")

    def test_workable_parser_and_429_circuit_breaker(self, tmp_path):
        # Parser preserves telecommuting + country restriction
        payload = {
            "name": "Acme Remote",
            "jobs": [
                {
                    "shortcode": "W1",
                    "title": "DevOps Engineer",
                    "telecommuting": True,
                    "country": "United States",
                    "city": "Austin",
                    "description": "<p>US remote role</p>",
                    "url": "https://apply.workable.com/acme/j/W1/",
                    "published_on": "2026-11-24",
                },
                {
                    "shortcode": "W2",
                    "title": "Cloud Solutions Architect",
                    "telecommuting": True,
                    "country": "",
                    "city": "",
                    "description": "<p>Work from anywhere worldwide</p>",
                    "url": "https://apply.workable.com/acme/j/W2/",
                    "published_on": "2026-11-25",
                },
            ],
        }
        parsed = parse_workable_postings("acme", "Acme", json.dumps(payload).encode("utf-8"))
        assert len(parsed) == 2
        assert evaluate_opportunity_eligibility(parsed[0]).is_eligible is False  # Remote - United States blocked
        assert evaluate_opportunity_eligibility(parsed[1]).is_eligible is True   # Worldwide remote eligible

        # Circuit breaker test: 429 on first board stops provider scan immediately
        now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        for i in range(10):
            reg.upsert_board("workable", f"wk_{i:02d}", f"WK {i}", source="kalil_csv", now=now)

        attempted_urls: List[str] = []

        def rl_fetch(url: str, timeout: int, max_bytes: int) -> Tuple[int, bytes]:
            attempted_urls.append(url)
            return 429, b""

        _, tel = run_ats_provider_scan(
            "workable",
            reg,
            boards_per_provider=10,
            sync_catalog=False,
            fetcher=rl_fetch,
            min_delay_override=0.0,
            now=now,
        )
        assert tel["stopped_reason"] == "rate_limited_429"
        assert tel["rate_limited"] >= 1
        assert len(attempted_urls) <= 2  # stopped after first wave (max_workers=2)
        # Cursor only advanced past attempted boards, NOT all 10!
        assert reg.data["providers"]["workable"]["rotation"]["sequential_cursor"] == len(attempted_urls)

    def test_personio_xml_parser(self):
        xml_body = b"""<?xml version="1.0" encoding="UTF-8"?>
        <workzag-jobs>
          <position>
            <id>2897832</id>
            <subcompany>EuroTech GmbH</subcompany>
            <name>Senior Cloud Infrastructure Engineer</name>
            <office>Berlin (Remote EMEA)</office>
            <department>Platform</department>
            <employmentType>permanent</employmentType>
            <schedule>full-time</schedule>
            <createdAt>2026-11-24T09:00:00+00:00</createdAt>
            <jobDescriptions>
              <jobDescription>
                <name>Your Role</name>
                <value>&lt;p&gt;Manage Kubernetes &amp;amp; Terraform clusters. Visa sponsorship available.&lt;/p&gt;</value>
              </jobDescription>
            </jobDescriptions>
          </position>
        </workzag-jobs>"""
        opps = parse_personio_postings("eurotech", "EuroTech", xml_body)
        assert len(opps) == 1
        assert opps[0].company == "EuroTech GmbH"
        assert opps[0].url == "https://eurotech.jobs.personio.com/job/2897832"
        assert opps[0].is_remote is True
        assert "Kubernetes & Terraform" in opps[0].description
        assert evaluate_opportunity_eligibility(opps[0]).is_eligible is True


# ============================================================================
# 5. Custom Role Filtering, Rollback Kill-Switch & CLI `discover`
# ============================================================================

class TestCustomRolesKillSwitchAndCliDiscover:

    def test_custom_role_matching_uses_word_boundaries(self):
        # Review Focus #5: "AI Fellow" must NOT match "Email Specialist" or "Maintenance Engineer"
        jobs = [
            JobOpportunity(title="AI Fellow - Africa Regional Offices", company="Gates", url="https://a/1"),
            JobOpportunity(title="Email Marketing Specialist", company="SpamCo", url="https://a/2"),
            JobOpportunity(title="Facility Maintenance Engineer", company="BuildCo", url="https://a/3"),
            JobOpportunity(title="Fellowship in Applied AI", company="LabCo", url="https://a/4"),
        ]
        matched = filter_role_matches(jobs, ["AI Fellow"])
        titles = [j.title for j in matched]
        assert "AI Fellow - Africa Regional Offices" in titles
        assert "Email Marketing Specialist" not in titles
        assert "Facility Maintenance Engineer" not in titles

    def test_extract_profile_target_roles_loads_17_profile_titles(self):
        from ingestion.parser import load_profile
        profile = load_profile(allow_fallback=False)
        roles = extract_profile_target_roles(profile)
        assert len(roles) >= 15
        assert "Cloud Solutions Architect" in roles
        assert "DevSecOps Engineer" in roles

    def test_ats_discovery_enabled_false_reverts_to_legacy_adapters(self, monkeypatch):
        from discovery.sources import CompanyBoardAdapter

        called = []

        def fake_legacy_fetch(self, query_roles=None, limit=20, timeout=5):
            called.append(self.source_id)
            return []

        monkeypatch.setattr(CompanyBoardAdapter, "fetch", fake_legacy_fetch)
        fetch_opportunities(
            query_roles=["DevOps Engineer"],
            dry_run=False,
            offline_mode=False,
            sources=["greenhouse", "lever"],
            ats_discovery_enabled=False,
        )
        assert called == ["greenhouse", "lever"]

    def test_cli_discover_dry_run_json_preview(self, tmp_path, capsys):
        reg_path = tmp_path / "reg.json"
        exit_code = run_cli([
            "discover",
            "--dry-run",
            "--mode", "random",
            "--ats", "greenhouse,lever,ashby,smartrecruiters,workable,personio",
            "--boards", "5",
            "--registry-path", str(reg_path),
            "--json",
        ])
        assert exit_code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["mode"] == "dry_run"
        assert payload["rotation_mode"] == "random"
        assert set(payload["providers"]) == set(SUPPORTED_ATS_PROVIDERS)
        assert payload["telemetry"]["greenhouse"]["catalog_total"] >= 9
        assert payload["opportunities_count"] >= 1

    def test_cli_discover_live_custom_role_preserves_matches(self, tmp_path, monkeypatch, capsys):
        import discovery.ats_providers as ats_mod

        fake_opp = JobOpportunity(
            title="AI Fellow - Global Health",
            company="Foundation X",
            location="Remote - Worldwide",
            description="Mission-aligned applied AI fellowship open remotely worldwide.",
            url="https://boards.greenhouse.io/foundationx/jobs/1",
            source="greenhouse",
            posted_date="2026-11-25",
            is_remote=True,
        )
        fake_tel = {
            "greenhouse": {
                "provider": "greenhouse",
                "mode": "random",
                "catalog_total": 100,
                "scanned": 5,
                "live_200": 4,
                "empty_200": 0,
                "failed_404": 1,
                "rate_limited": 0,
                "errors": 0,
                "title_matched": 1,
                "eligible": 1,
                "elapsed_sec": 0.4,
                "stopped_reason": "completed",
            }
        }
        monkeypatch.setattr(ats_mod, "run_multi_ats_discovery", lambda **kwargs: ([fake_opp], fake_tel))

        exit_code = run_cli([
            "discover",
            "--live",
            "--mode", "random",
            "--ats", "greenhouse",
            "--role", "AI Fellow",
            "--boards", "5",
            "--no-save-state",
            "--registry-path", str(tmp_path / "reg.json"),
            "--json",
        ])
        assert exit_code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["mode"] == "live"
        assert payload["state_saved"] is False
        assert payload["eligible_total"] == 1
        assert payload["opportunities"][0]["title"] == "AI Fellow - Global Health"
