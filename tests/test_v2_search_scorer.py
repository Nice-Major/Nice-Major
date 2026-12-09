"""
V2 Test Suite for Task 2: Exhaustive Job Search, Filter Hardening & De-Compressed Scoring.
Module: tests.test_v2_search_scorer

Covers:
- discovery.filters: line 210 fix, multi-region remote admission, non-US geo locks + overrides,
  sentence-scoped NO_SPONSORSHIP_PATTERNS, expanded visa cues, title in visa_ok.
- discovery.verifier: live default reference_date in is_fresh_date, drop_inactive & max_age_days.
- discovery.sources, discovery.ats_providers, discovery.board_registry, data/company-boards.json:
  RemoteOK 4MB, 10s timeouts, concurrent non-ATS execution, multi-tag Jobicy, 3-page Arbeitnow,
  Himalayas & WorkingNomads adapters, tightened filter_role_matches, 21-day geo-yield backoff,
  all 6 ATS providers seeded.
- engine.competency & engine.scorer: compound token-rule title matcher, non-tech blocklist,
  expanded CANONICAL_TECH_MAP (+70 skills), word-boundary metrics, de-compressed 5-dim scoring
  with >= 15 pt spread.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sys
import threading
import time
from pathlib import Path
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.ats_providers import filter_role_matches
from discovery.board_registry import BoardRegistry, SUPPORTED_ATS_PROVIDERS
from discovery.filters import (
    detect_visa_sponsorship,
    evaluate_opportunity_eligibility,
    has_incompatible_remote_region,
    is_remote_eligible,
)
from discovery.models import JobOpportunity
from discovery.sources import (
    ArbeitnowAdapter,
    JobicyAdapter,
    RemoteOKAdapter,
    fetch_opportunities,
    load_curated_board_entries,
    registry,
)
from discovery.verifier import is_fresh_date, verify_opportunities
from engine.competency import CANONICAL_TECH_MAP, extract_keywords
from engine.scorer import DIMENSION_WEIGHTS, evaluate_job
from ingestion.parser import get_embedded_default_profile, load_profile_from_dict


# ============================================================================
# 1. Geo-Filter & Visa Sponsorship Hardening (discovery.filters)
# ============================================================================

class TestGeoFilterV2:
    """Review Focus #1: Multi-region remote admission, non-US locks, and sentence-scoped visa logic."""

    @pytest.mark.parametrize("location,description", [
        ("Remote-first", "Join our distributed engineering team."),
        ("Remote-friendly", "Cloud platform engineering role."),
        ("Remote - Full-time", "Full-time remote DevOps engineering position."),
        ("Remote - UTC+1", "Synchronous European and West African timezone overlap."),
        ("Remote - WAT", "Work remotely in West Africa Time."),
        ("Remote - GMT", "Remote role aligned to GMT / UTC+0."),
        ("Remote - CEST", "Remote engineering role in European business hours."),
        ("Remote - Nigeria", "Open to engineers working remotely from Lagos, Nigeria."),
        ("Remote - West Africa", "Distributed cloud engineering across Sub-Saharan Africa."),
        ("Remote - Americas, EMEA, APAC", "Globally distributed engineering team."),
        ("Remote - UK / EMEA / UTC+1", "Multi-region EMEA cloud engineering role."),
        ("Remote (US, EMEA, APAC)", "Global engineering org hiring across Americas and EMEA."),
        ("", "This role is location independent and open to candidates anywhere in the world."),
        ("", "Globally distributed remote-first team working in European business hours."),
    ])
    def test_positive_remote_and_multi_region_postings_admitted(self, location, description):
        job = {
            "title": "Senior Cloud Engineer",
            "company": "GlobalTech",
            "location": location,
            "description": description,
            "is_remote": True if location else False,
        }
        res = evaluate_opportunity_eligibility(job)
        assert res.is_eligible is True, f"Expected eligible for location={location!r}, desc={description!r}"
        assert res.remote_eligible_nigeria is True
        assert has_incompatible_remote_region(location) is False

    @pytest.mark.parametrize("location,description", [
        ("Remote - US only", "US only engineering role."),
        ("Remote - Canada only", "Must reside in Canada."),
        ("Remote - UK only", "Candidates must have the right to work in the UK."),
        ("Remote - EU residents only", "EU residents only for payroll compliance."),
        ("Remote - LATAM only", "Hiring exclusively in Latin America."),
        ("Remote - India only", "Remote within India only."),
        ("Remote - APAC only", "APAC only remote position."),
        ("London, UK", "Must have right to work in the UK without sponsorship."),
    ])
    def test_incompatible_geo_locks_rejected_without_override(self, location, description):
        job = {
            "title": "Cloud Infrastructure Engineer",
            "company": "RegionalCorp",
            "location": location,
            "description": description,
        }
        res = evaluate_opportunity_eligibility(job)
        assert res.is_eligible is False, f"Expected rejected for location={location!r}, desc={description!r}"
        assert res.remote_eligible_nigeria is False

    @pytest.mark.parametrize("location,description", [
        ("London, UK (UK only)", "UK Tier 2 Certificate of Sponsorship provided for strong candidates."),
        ("Berlin, Germany", "We sponsor EU Blue Card and provide immigration sponsorship."),
        ("London, UK", "Eligible for Global Talent Visa endorsement and visa & relocation support."),
        ("Remote - EU only", "EU Blue Card visa sponsorship available for international engineers."),
    ])
    def test_visa_sponsorship_overrides_non_us_geo_lock(self, location, description):
        job = {
            "title": "Cloud Solutions Architect",
            "company": "EuroCloud",
            "location": location,
            "description": description,
        }
        res = evaluate_opportunity_eligibility(job)
        assert res.is_eligible is True
        assert res.visa_sponsorship is True

    def test_sentence_scoped_no_sponsorship_allows_other_region_visa_offer(self):
        text = (
            "We cannot sponsor US H-1B visas for American entities. "
            "However, we provide EU Blue Card and UK Skilled Worker visa sponsorship for our European offices."
        )
        assert detect_visa_sponsorship(text) is True

    def test_sentence_scoped_no_sponsorship_still_rejects_form_question(self):
        text = (
            "Visa sponsorship is not available for this position. "
            "Please confirm whether you will require visa sponsorship."
        )
        assert detect_visa_sponsorship(text) is False

    def test_title_included_in_visa_ok(self):
        job = {
            "title": "Senior DevOps Engineer (EU Blue Card Visa Sponsorship)",
            "company": "BerlinCloud GmbH",
            "location": "Berlin, Germany",
            "description": "Build Terraform and Kubernetes infrastructure on AWS.",
        }
        res = evaluate_opportunity_eligibility(job)
        assert res.visa_sponsorship is True
        assert res.is_eligible is True


# ============================================================================
# 2. Verifier Freshness & Inactive Filtering (discovery.verifier)
# ============================================================================

class TestVerifierV2:
    """Tests live default reference_date and drop_inactive / max_age_days filtering."""

    def test_is_fresh_date_defaults_to_live_utc_now(self):
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(days=5)).strftime("%Y-%m-%d")
        old_40d = (now - timedelta(days=40)).strftime("%Y-%m-%d")
        ancient = (now - timedelta(days=90)).strftime("%Y-%m-%d")

        assert is_fresh_date(recent, max_days=30) is True
        assert is_fresh_date(old_40d, max_days=30) is False
        assert is_fresh_date(old_40d, max_days=45) is True
        assert is_fresh_date(ancient, max_days=45) is False

    def test_verify_opportunities_drop_inactive_and_stale_keeps_blank_dates(self):
        now = datetime.now(timezone.utc)
        fresh_date = (now - timedelta(days=10)).strftime("%Y-%m-%d")
        stale_date = (now - timedelta(days=60)).strftime("%Y-%m-%d")

        opps = [
            JobOpportunity(
                id="active-fresh",
                title="DevOps Engineer",
                company="GoodCo",
                url="https://careers.goodco.example/job/active",
                posted_date=fresh_date,
            ),
            JobOpportunity(
                id="active-blank-date",
                title="Cloud Engineer",
                company="NoDateCo",
                url="https://careers.nodate.example/job/active",
                posted_date="",
            ),
            JobOpportunity(
                id="active-stale",
                title="Platform Engineer",
                company="OldCo",
                url="https://careers.oldco.example/job/active",
                posted_date=stale_date,
            ),
            JobOpportunity(
                id="dead-404",
                title="SRE",
                company="DeadCo",
                url="https://careers.deadco.example/job/test_url_404",
                posted_date=fresh_date,
            ),
        ]

        kept_all = verify_opportunities(list(opps), offline_mode=True, drop_inactive=False)
        assert len(kept_all) == 4

        filtered = verify_opportunities(list(opps), offline_mode=True, drop_inactive=True, max_age_days=45)
        kept_ids = [o.id for o in filtered]
        assert kept_ids == ["active-fresh", "active-blank-date"]


# ============================================================================
# 3. Discovery Sources, Tightened ATS Filter, Geo-Yield Backoff & 6-ATS Seeds
# ============================================================================

class TestDiscoverySourcesAndAtsV2:

    def test_remoteok_uses_4mb_limit_and_10s_timeout(self, monkeypatch):
        adapter = RemoteOKAdapter()
        captured = {}

        def fake_fetch(url, timeout=10, max_bytes=512 * 1024):
            captured["timeout"] = timeout
            captured["max_bytes"] = max_bytes
            payload = [
                {"legal": "notice"},
                {
                    "id": "101",
                    "position": "Cloud Infrastructure Engineer",
                    "company": "RemoteCo",
                    "location": "Worldwide",
                    "description": "AWS Kubernetes Terraform",
                    "url": "https://remoteok.com/remote-jobs/101",
                    "date": "2026-12-08T10:00:00Z",
                    "tags": ["cloud", "devops"],
                },
            ]
            return 200, json.dumps(payload).encode("utf-8")

        monkeypatch.setattr(adapter, "fetch_url", fake_fetch)
        jobs = adapter.fetch(query_roles=["Cloud Engineer"])
        assert len(jobs) == 1
        assert captured["max_bytes"] == 4 * 1024 * 1024
        assert captured["timeout"] >= 10

    def test_jobicy_multi_tag_queries_deduplicate(self, monkeypatch):
        adapter = registry.get("jobicy")
        assert isinstance(adapter, JobicyAdapter)
        urls_called = []

        def fake_fetch(url, timeout=10, max_bytes=2 * 1024 * 1024):
            urls_called.append(url)
            tag = "devops" if "tag=devops" in url else ("cloud" if "tag=cloud" in url else "general")
            payload = {
                "jobs": [
                    {
                        "id": f"job-{tag}",
                        "jobTitle": f"Senior {tag.title()} Engineer",
                        "companyName": f"{tag.title()} Corp",
                        "jobGeo": "Worldwide",
                        "jobDescription": "Cloud and DevOps role",
                        "url": f"https://jobicy.com/jobs/{tag}-1",
                        "publishedAt": "2026-12-08T00:00:00Z",
                    }
                ]
            }
            return 200, json.dumps(payload).encode("utf-8")

        monkeypatch.setattr(adapter, "fetch_url", fake_fetch)
        jobs = adapter.fetch(query_roles=["DevOps Engineer", "Cloud Engineer"], limit=20)
        assert any("tag=devops" in u for u in urls_called)
        assert any("tag=cloud" in u for u in urls_called)
        assert any("tag=sysadmin" in u for u in urls_called)
        assert len(jobs) >= 2

    def test_arbeitnow_paginates_up_to_3_pages(self, monkeypatch):
        adapter = ArbeitnowAdapter()
        urls_called = []

        def fake_fetch(url, timeout=10, max_bytes=4 * 1024 * 1024):
            urls_called.append(url)
            page = 1
            if "page=2" in url:
                page = 2
            elif "page=3" in url:
                page = 3
            payload = {
                "data": [
                    {
                        "slug": f"cloud-eng-p{page}",
                        "title": f"Cloud Infrastructure Engineer P{page}",
                        "company_name": f"EuroCloud {page}",
                        "location": "Remote - EMEA",
                        "description": "Terraform and Kubernetes",
                        "url": f"https://arbeitnow.com/jobs/cloud-eng-p{page}",
                        "remote": True,
                        "tags": ["cloud"],
                    }
                ],
                "links": {"next": f"https://www.arbeitnow.com/api/job-board-api?page={page + 1}"},
            }
            return 200, json.dumps(payload).encode("utf-8")

        monkeypatch.setattr(adapter, "fetch_url", fake_fetch)
        jobs = adapter.fetch(query_roles=["Cloud Engineer"], limit=20)
        assert len(urls_called) == 3
        assert len(jobs) == 3

    def test_himalayas_and_workingnomads_registered_and_parse(self, monkeypatch):
        from discovery.sources import HimalayasAdapter, SourceRegistry, WorkingNomadsAdapter

        reg = SourceRegistry()
        assert "himalayas" in reg.list_sources()
        assert "workingnomads" in reg.list_sources()
        assert isinstance(reg.get("himalayas"), HimalayasAdapter)
        assert isinstance(reg.get("workingnomads"), WorkingNomadsAdapter)

        h_adapter = HimalayasAdapter()
        h_payload = {
            "jobs": [
                {
                    "guid": "him-1",
                    "title": "Senior DevOps Engineer",
                    "companyName": "DistributedCo",
                    "locationRestrictions": [],
                    "description": "<p>Kubernetes, Terraform, AWS</p>",
                    "applicationLink": "https://himalayas.app/jobs/him-1",
                    "pubDate": 1796688000,
                    "categories": ["DevOps", "Cloud"],
                },
                {
                    "guid": "him-2",
                    "title": "Cloud Engineer",
                    "companyName": "EmeaCo",
                    "locationRestrictions": ["EMEA", "Nigeria"],
                    "description": "<p>Azure and AWS</p>",
                    "applicationLink": "https://himalayas.app/jobs/him-2",
                    "pubDate": "2026-12-07T12:00:00Z",
                    "categories": ["Cloud"],
                },
            ]
        }
        monkeypatch.setattr(h_adapter, "fetch_url", lambda url, timeout=10, max_bytes=4*1024*1024: (200, json.dumps(h_payload).encode("utf-8")))
        h_jobs = h_adapter.fetch(query_roles=["DevOps Engineer", "Cloud Engineer"])
        assert len(h_jobs) == 2
        assert h_jobs[0].location == "Remote - Worldwide"
        assert "EMEA" in h_jobs[1].location
        assert h_jobs[0].source == "himalayas"

        wn_adapter = WorkingNomadsAdapter()
        wn_payload = [
            {
                "url": "https://www.workingnomads.com/jobs/wn-1",
                "title": "Site Reliability Engineer",
                "company_name": "NomadCloud",
                "category_name": "System Administration",
                "tags": "devops,kubernetes,aws",
                "location": "Anywhere",
                "description": "<p>Operate production Kubernetes clusters.</p>",
                "pub_date": "2026-12-08T08:00:00Z",
            },
            {
                "url": "https://www.workingnomads.com/jobs/wn-2",
                "title": "Senior Copywriter",
                "company_name": "ContentCo",
                "category_name": "Writing",
                "tags": "writing",
                "location": "Anywhere",
                "description": "Write blog posts.",
                "pub_date": "2026-12-08T08:00:00Z",
            },
        ]
        monkeypatch.setattr(wn_adapter, "fetch_url", lambda url, timeout=10, max_bytes=4*1024*1024: (200, json.dumps(wn_payload).encode("utf-8")))
        wn_jobs = wn_adapter.fetch(query_roles=["Dev(Sec)Ops Engineer"])
        assert len(wn_jobs) == 1
        assert wn_jobs[0].source == "workingnomads"
        assert wn_jobs[0].title == "Site Reliability Engineer"

    def test_non_ats_adapters_run_concurrently(self, monkeypatch):
        active_threads = []
        lock = threading.Lock()
        barrier = threading.Barrier(2, timeout=2.0)

        class ConcurrentFakeAdapter:
            def __init__(self, source_id):
                self.source_id = source_id
                self.name = source_id

            def fetch(self, query_roles=None, limit=20):
                with lock:
                    active_threads.append(threading.current_thread().ident)
                # Will raise BrokenBarrierError if executed sequentially!
                barrier.wait()
                return [
                    JobOpportunity(
                        id=f"{self.source_id}-1",
                        title="DevOps Engineer",
                        company=f"{self.source_id}Co",
                        location="Remote - Worldwide",
                        url=f"https://{self.source_id}.example/jobs/1",
                        source=self.source_id,
                    )
                ]

        monkeypatch.setattr(
            registry,
            "_adapters",
            {
                "alpha": ConcurrentFakeAdapter("alpha"),
                "beta": ConcurrentFakeAdapter("beta"),
            },
        )
        jobs = fetch_opportunities(sources=["alpha", "beta"], offline_mode=False, dry_run=False, limit=10)
        assert len(jobs) == 2
        assert len(set(active_threads)) == 2

    def test_filter_role_matches_rejects_bare_nontech_noise_and_admits_tech_qualified(self):
        canonical_roles = [
            "Cloud Solutions Architect",
            "Cloud Infrastructure Engineer",
            "Dev(Sec)Ops Engineer",
            "System Administrator",
            "IT Specialist/Administrator",
            "Technical Support Engineer",
        ]
        jobs = [
            JobOpportunity(title="Enterprise Sales Manager - AWS", company="A", url="https://a/1"),
            JobOpportunity(title="HR Support Specialist", company="B", url="https://b/2"),
            JobOpportunity(title="Customer Support Specialist", company="C", url="https://c/3"),
            JobOpportunity(title="Office Administrator", company="D", url="https://d/4"),
            JobOpportunity(title="Platform Sales Manager", company="E", url="https://e/5"),
            JobOpportunity(title="Marketing Platform Specialist", company="F", url="https://f/6"),
            JobOpportunity(title="Cloud Support Engineer", company="G", url="https://g/7"),
            JobOpportunity(title="L3 Technical Support Engineer", company="H", url="https://h/8"),
            JobOpportunity(title="Linux System Administrator", company="I", url="https://i/9"),
            JobOpportunity(title="AI Platform Engineer", company="J", url="https://j/10"),
            JobOpportunity(title="Kubernetes Production Engineer", company="K", url="https://k/11"),
            JobOpportunity(title="IT Administrator", company="L", url="https://l/12"),
        ]
        matched = filter_role_matches(jobs, canonical_roles)
        titles = {j.title for j in matched}

        for noise in (
            "Enterprise Sales Manager - AWS",
            "HR Support Specialist",
            "Customer Support Specialist",
            "Office Administrator",
            "Platform Sales Manager",
            "Marketing Platform Specialist",
        ):
            assert noise not in titles, f"Noise title should be rejected: {noise}"

        for good in (
            "Cloud Support Engineer",
            "L3 Technical Support Engineer",
            "Linux System Administrator",
            "AI Platform Engineer",
            "Kubernetes Production Engineer",
            "IT Administrator",
        ):
            assert good in titles, f"Valid tech title should be admitted: {good}"

    def test_board_registry_21_day_geo_yield_backoff(self, tmp_path):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        reg = BoardRegistry(path=tmp_path / "reg.json")
        reg.upsert_board("greenhouse", "us_only_co", "USOnlyCo", source="kalil_csv", now=now)

        # Scan 1 & 2 with 0 eligible -> normal 7d cooldown
        reg.commit_attempt("greenhouse", "us_only_co", 200, job_count=15, match_count=4, eligible_count=0, now=now)
        rec = reg.data["providers"]["greenhouse"]["boards"]["us_only_co"]
        assert reg._is_due(rec, now + timedelta(days=7)) is True

        t2 = now + timedelta(days=7)
        reg.commit_attempt("greenhouse", "us_only_co", 200, job_count=15, match_count=4, eligible_count=0, now=t2)
        assert reg._is_due(rec, t2 + timedelta(days=7)) is True

        # Scan 3 with 0 eligible -> 21-day geo-yield backoff!
        t3 = t2 + timedelta(days=7)
        reg.commit_attempt("greenhouse", "us_only_co", 200, job_count=15, match_count=4, eligible_count=0, now=t3)
        assert rec.get("consecutive_zero_eligible") == 3
        assert reg._is_due(rec, t3 + timedelta(days=20)) is False
        assert reg._is_due(rec, t3 + timedelta(days=21)) is True

        # When it later yields >=1 eligible, streak resets to 0
        t4 = t3 + timedelta(days=21)
        reg.commit_attempt("greenhouse", "us_only_co", 200, job_count=15, match_count=4, eligible_count=1, now=t4)
        assert rec.get("consecutive_zero_eligible") == 0
        assert reg._is_due(rec, t4 + timedelta(hours=24)) is True

    def test_company_boards_seeded_across_all_6_ats_providers(self):
        for provider in SUPPORTED_ATS_PROVIDERS:
            entries = load_curated_board_entries(provider)
            assert len(entries) >= 3, f"Expected >= 3 seeded EMEA/remote boards for {provider}, got {len(entries)}"


# ============================================================================
# 4. Competency Compound Titles, Expanded Skills & De-Compressed Scorer
# ============================================================================

class TestCompetencyAndScorerV2:

    @pytest.fixture
    def profile(self):
        return load_profile_from_dict(get_embedded_default_profile())

    @pytest.mark.parametrize("title", [
        "AWS Cloud Engineer",
        "Kubernetes Engineer",
        "MLOps Engineer",
        "AI Infrastructure Engineer",
        "Production Engineer",
        "Azure Solutions Architect",
    ])
    def test_compound_token_rule_title_matcher_admits_composite_titles(self, profile, title):
        jd = f"{title} | Remote - Worldwide\n\nBuild and automate AWS, Azure, Kubernetes, and Terraform platforms."
        res = evaluate_job(profile, jd)
        assert res.breakdown["title"] >= 85.0, f"Title {title!r} got title={res.breakdown['title']}"
        assert res.overall_score > 0.0

    @pytest.mark.parametrize("title", [
        "Enterprise Sales Manager - AWS",
        "HR Support Specialist",
        "Cloud Marketing Manager",
        "Technical Recruiter - Kubernetes",
        "Senior Copywriter - DevOps",
    ])
    def test_nontech_blocklist_returns_zero_even_with_cloud_keywords(self, profile, title):
        jd = (
            f"{title} | Remote - Worldwide\n\n"
            "Work closely with AWS, Azure, Kubernetes, Terraform, CI/CD, and 99.9% uptime SLA teams."
        )
        res = evaluate_job(profile, jd)
        assert res.breakdown["title"] == 0.0
        assert res.overall_score == 0.0

    def test_canonical_tech_map_expanded_and_extracts_market_skills(self):
        assert len(CANONICAL_TECH_MAP) >= 160
        jd = (
            "Requirements: Java, Python, Go, Kafka, Datadog, Splunk, ArgoCD, OpenShift, "
            "Pulumi, HashiCorp Vault, PostgreSQL, PyTorch, LangChain, vLLM."
        )
        extracted = {k.lower() for k in extract_keywords(jd)}
        for expected in (
            "java", "kafka", "datadog", "splunk", "argocd",
            "openshift", "pulumi", "postgresql", "pytorch", "langchain", "vllm",
        ):
            assert any(expected in k for k in extracted), f"Missing extracted skill: {expected} in {extracted}"
        assert any("go" in k for k in extracted)
        assert any("vault" in k for k in extracted)

        # Ensure English verb "go" does NOT falsely trigger Go extraction
        prose_only = "We want candidates ready to go above and beyond to maintain html pages."
        prose_kw = {k.lower() for k in extract_keywords(prose_only)}
        assert not any("go" in k for k in prose_kw)

    def test_metrics_word_boundaries_prevent_false_ha_ai_ml_hits(self, profile):
        # Contains 'hardware' (ha), 'maintain'/'email' (ai), 'html' (ml) — NONE are real KPI pillars!
        jd = (
            "System Administrator | Remote - Worldwide\n\n"
            "Maintain email servers, hardware inventory, and html intranet documentation using Linux and Bash."
        )
        res = evaluate_job(profile, jd)
        assert res.breakdown["metrics"] == 50.0, f"Expected baseline 50.0, got {res.breakdown['metrics']}"

    def test_certs_baseline_72_and_pursuing_cert_credit_50_percent(self, profile):
        jd_no_certs = "Cloud Engineer | Remote - Worldwide\n\nManage AWS, Azure, Docker, and Kubernetes."
        res_none = evaluate_job(profile, jd_no_certs)
        assert res_none.breakdown["certs"] == 72.0

        jd_cyberops = "DevSecOps Engineer | Remote - Worldwide\n\nCisco CyberOps Associate (CBROPS) required."
        res_pursue = evaluate_job(profile, jd_cyberops)
        assert res_pursue.breakdown["certs"] == 50.0

    def test_mobility_graded_tiers(self, profile):
        base = "\n\nBuild AWS, Azure, Kubernetes, and Terraform platforms."
        r_emea = evaluate_job(profile, "DevOps Engineer | Remote - EMEA (UTC+1)" + base)
        r_visa = evaluate_job(profile, "DevOps Engineer | London, UK\n\nUK Skilled Worker visa sponsorship provided." + base)
        r_generic = evaluate_job(profile, "DevOps Engineer | Remote" + base)
        r_neutral = evaluate_job(profile, "DevOps Engineer | London, UK" + base)
        r_disq = evaluate_job(profile, "DevOps Engineer | Remote - US Only" + base)

        assert r_emea.breakdown["mobility"] == 100.0
        assert r_visa.breakdown["mobility"] == 95.0
        assert r_generic.breakdown["mobility"] == 86.0
        assert r_neutral.breakdown["mobility"] == 60.0
        assert r_disq.breakdown["mobility"] == 0.0

    def test_decompressed_score_spread_at_least_15_points(self, profile):
        assert abs(sum(DIMENSION_WEIGHTS.values()) - 1.0) < 1e-6

        jd_strong = (
            "Senior DevOps Engineer | Remote - Worldwide (EMEA / UTC+1)\n\n"
            "Requires AWS, Microsoft Azure, Kubernetes (KCNA certified), AWS Certified Solutions Architect, "
            "Terraform, Docker, GitHub Actions, Azure OpenAI, FinOps cost optimization, 99.9% uptime SLA, "
            "and L3 root-cause analysis (RCA) automation."
        )
        jd_medium = (
            "Kubernetes Engineer | Remote\n\n"
            "Work with Kubernetes, Terraform, AWS, Docker, GitLab CI, Datadog, ArgoCD, and Go."
        )
        jd_weak = (
            "Junior Cloud Engineer | Remote\n\n"
            "Requires Java, Kafka, OpenShift, Splunk, Pulumi, HashiCorp Vault, PostgreSQL, "
            "PyTorch, LangChain, vLLM, and AWS."
        )

        s_strong = evaluate_job(profile, jd_strong).overall_score
        s_medium = evaluate_job(profile, jd_medium).overall_score
        s_weak = evaluate_job(profile, jd_weak).overall_score

        assert s_strong > s_medium > s_weak > 0.0
        spread = s_strong - s_weak
        assert spread >= 15.0, f"Expected spread >= 15 pts, got {spread:.2f} ({s_strong} vs {s_weak})"
