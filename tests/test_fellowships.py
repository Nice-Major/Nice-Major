"""
Hermetic Test Suite for Dedicated AI Fellowship Discovery & Packet Engine (G8).
Tests:
- data/fellowship-sources.json & data/templates/roles/ai_fellow.json contracts
- evaluate_fellowship_eligibility (Nigeria/Africa/Global/Visa vs US/UK/CA-only & PhD/Faculty-only)
- Tier A Workday CXS JSON, ReliefWeb v2 JSON, and filtered RSS XML parsing
- Tier B Watchlist milestone alerting (30d -> 14d -> quiet day 13 -> 7d) via fellowship_history.json
- generate_fellowship_packet (.md/.docx/.pdf + Portal_Application_Guide.md, %PDF/PK headers,
  zero Credly, zero mailto leak, zero pursuingSkills leak, Fact Judge pass, fixture isolation)
"""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from discovery.fellowships import (
    DEFAULT_FELLOWSHIP_SOURCES_PATH,
    FellowshipOpportunity,
    compute_deadline_milestone,
    evaluate_fellowship_eligibility,
    fetch_fellowships,
    generate_fellowship_packet,
    parse_reliefweb_v2_response,
    parse_rss_fellowships_xml,
    parse_workday_cxs_response,
    record_fellowship_alerts,
)
from ingestion.parser import load_profile, load_profile_from_dict
from tailoring.llm_tailor import verify_grounded_text


PROJECT_ROOT = Path(__file__).resolve().parent.parent
AI_FELLOW_TEMPLATE_PATH = PROJECT_ROOT / "data" / "templates" / "roles" / "ai_fellow.json"


# ============================================================================
# 1. Registry & Template Contract Tests
# ============================================================================

def test_fellowship_sources_registry_contains_verified_tiers():
    assert DEFAULT_FELLOWSHIP_SOURCES_PATH.is_file()
    raw = json.loads(DEFAULT_FELLOWSHIP_SOURCES_PATH.read_text(encoding="utf-8"))

    assert raw["schema_version"] == 1
    tier_a_types = {feed["type"] for feed in raw["tier_a_feeds"]}
    assert "workday_cxs" in tier_a_types
    assert "reliefweb_v2" in tier_a_types
    assert "rss" in tier_a_types

    watchlist_by_slug = {item["slug"]: item for item in raw["tier_b_watchlist"]}
    required_slugs = {
        "mozilla_foundation_fellowship_2027",
        "openai_foundation_fellowship_2027",
        "gates_foundation_africa_ai_fellows",
        "au_digital_innovation_fellowship",
        "code_for_africa_fellowship",
        "sataf_nigeria_ai_fellowship",
        "spar_ai_alignment_fellowship",
        "ai_safety_nigeria_fellowship",
        "data_org_can_fellowship",
    }
    assert required_slugs.issubset(watchlist_by_slug.keys())

    mozilla = watchlist_by_slug["mozilla_foundation_fellowship_2027"]
    assert mozilla["deadline"] == "2026-12-17"
    assert "mozillafoundation.org" in mozilla["url"]
    assert mozilla["apply_url"] == "https://mzl.la/fellowshipsLOI"

    openai = watchlist_by_slug["openai_foundation_fellowship_2027"]
    assert openai["deadline"] == "2027-01-06"
    assert "fellowship.sites.openaifoundation.org" in openai["url"]

    raw_text = DEFAULT_FELLOWSHIP_SOURCES_PATH.read_text(encoding="utf-8").lower()
    assert "credly.com" not in raw_text
    assert "youracclaim.com" not in raw_text


def test_ai_fellow_role_template_ssot_grounding():
    assert AI_FELLOW_TEMPLATE_PATH.is_file()
    tpl = json.loads(AI_FELLOW_TEMPLATE_PATH.read_text(encoding="utf-8"))

    required_keys = {
        "template_id",
        "display_name",
        "target_titles",
        "headline",
        "summary",
        "skill_category_order",
        "pruned_skills",
        "bullet_priority_keywords",
        "ats_keyword_bank",
        "certification_priority",
        "cover_letter_blueprint",
    }
    assert required_keys.issubset(tpl.keys())
    assert tpl["template_id"] == "ai_fellow"

    serialized = json.dumps(tpl).lower()
    assert "credly.com" not in serialized
    assert "youracclaim.com" not in serialized
    # Pursuing CyberOps syllabus terms must NOT leak into core skills/prose
    for forbidden_unqualified in ("wireshark", "tcpdump", "netflow", "mitre att&ck", "siem", "ids/ips", "nist sp 800-61"):
        assert forbidden_unqualified not in serialized

    profile = load_profile()
    ok, errors = verify_grounded_text(tpl["summary"], profile)
    assert ok, f"ai_fellow summary failed Fact Judge: {errors}"

    blueprint_text = "\n\n".join(tpl["cover_letter_blueprint"]["paragraphs"].values()).format(
        organization="Mozilla Foundation",
        fellowship_title="Mozilla Foundation Fellowship (2027-2028)",
    )
    ok_bp, errors_bp = verify_grounded_text(blueprint_text, profile, job_text="12-month fellowship 2-year fellowship")
    assert ok_bp, f"ai_fellow blueprint failed Fact Judge: {errors_bp}"


# ============================================================================
# 2. Eligibility Gate Tests
# ============================================================================

@pytest.mark.parametrize(
    "item,expected_ok",
    [
        # Allowed: Abuja / Nigeria local work auth (Gates Africa AI Fellow)
        (
            {
                "title": "AI Fellow - Africa Regional Offices",
                "organization": "Gates Foundation",
                "location": "Abuja, Nigeria; Nairobi, Kenya",
                "eligibility": "Bachelor's or Master's in Computer Science. Must be able to legally work in the country without visa sponsorship.",
            },
            True,
        ),
        # Allowed: OpenAI Foundation Fellowship (no visa sponsorship, but Nigeria is an official host country)
        (
            {
                "title": "OpenAI Foundation Fellowship",
                "organization": "OpenAI Foundation",
                "location": "Nigeria, Kenya, South Africa, UK, US",
                "eligibility": "2+ years experience. Matches depend on work authorization; host organizations do not sponsor visas. Nigeria is a participating host country.",
            },
            True,
        ),
        # Allowed: Global Remote (Mozilla Foundation Fellowship)
        (
            {
                "title": "Mozilla Foundation Fellowship 2027-2028",
                "organization": "Mozilla Foundation",
                "location": "Global Remote",
                "eligibility": "Open worldwide. No US citizenship or work authorization required.",
            },
            True,
        ),
        # Allowed: International with explicit visa sponsorship
        (
            {
                "title": "Global AI Policy & Systems Fellow",
                "organization": "Civic AI Lab",
                "location": "London, UK (Visa Sponsored)",
                "eligibility": "Visa sponsorship and relocation provided for international fellows.",
            },
            True,
        ),
        # Allowed: Degree list that INCLUDES Bachelor's alongside PhD
        (
            {
                "title": "Applied AI Fellow",
                "organization": "Africa AI Hub",
                "location": "Lagos, Nigeria",
                "eligibility": "Candidates with a Bachelor's, Master's, or PhD in Computer Science are welcome.",
            },
            True,
        ),
        # Hard-Reject: Anthropic Fellows (US/UK/Canada work auth only without sponsorship)
        (
            {
                "title": "Anthropic Fellows Program",
                "organization": "Anthropic",
                "location": "San Francisco, CA / London / Toronto",
                "eligibility": "Applicants must already be authorized to work in the US, UK, or Canada without visa sponsorship.",
            },
            False,
        ),
        # Hard-Reject: US citizens / US work auth only
        (
            {
                "title": "Federal AI Innovation Fellowship",
                "organization": "US Digital Corps",
                "location": "Washington, DC (Remote - US only)",
                "eligibility": "US citizens only. Must be authorized to work in the United States without sponsorship.",
            },
            False,
        ),
        # Hard-Reject: UK right to work only
        (
            {
                "title": "UK Public Sector AI Fellowship",
                "organization": "GovTech UK",
                "location": "London, UK",
                "eligibility": "Right to work in the UK required. No visa sponsorship available.",
            },
            False,
        ),
        # Hard-Reject: Schmidt Sciences Faculty Fellows (PhD / Faculty only)
        (
            {
                "title": "Schmidt Sciences AI2050 Faculty Fellows",
                "organization": "Schmidt Sciences",
                "location": "Global",
                "eligibility": "Open exclusively to tenure-track university faculty who hold a PhD.",
            },
            False,
        ),
        # Hard-Reject: PhD required without Bachelor's/Master's pathway
        (
            {
                "title": "Postdoctoral AI Alignment Fellowship",
                "organization": "Frontier Research Institute",
                "location": "Global Remote",
                "eligibility": "PhD required in machine learning or computer science. Postdoctoral fellows only.",
            },
            False,
        ),
    ],
)
def test_evaluate_fellowship_eligibility(item, expected_ok):
    eligible, reason = evaluate_fellowship_eligibility(item)
    assert eligible is expected_ok, f"Unexpected eligibility={eligible} ({reason}) for {item['title']}"
    assert isinstance(reason, str) and len(reason) > 0


# ============================================================================
# 3. Tier A Structured Feed Parsers (Hermetic Mock Payloads)
# ============================================================================

def test_parse_workday_cxs_response():
    mock_payload = {
        "total": 2,
        "jobPostings": [
            {
                "title": "AI Fellow - Africa Regional Offices",
                "locationsText": "Abuja, Nigeria",
                "externalPath": "/job/Abuja-Nigeria/AI-Fellow-Africa_B029999",
                "postedOn": "Posted 2 Days Ago",
                "bulletFields": ["B029999", "Full time"],
            },
            {
                "title": "Senior Program Officer, US Advocacy",
                "locationsText": "Washington, DC",
                "externalPath": "/job/Washington-DC/SPO_B029998",
                "postedOn": "Posted 5 Days Ago",
                "bulletFields": ["B029998"],
            },
        ],
    }
    items = parse_workday_cxs_response(
        mock_payload,
        organization="Gates Foundation",
        portal_base_url="https://gatesfoundation.wd1.myworkdayjobs.com/en-US/Gates",
        source_id="gates_foundation_workday",
    )
    assert len(items) == 1
    assert items[0]["title"] == "AI Fellow - Africa Regional Offices"
    assert items[0]["url"] == "https://gatesfoundation.wd1.myworkdayjobs.com/en-US/Gates/job/Abuja-Nigeria/AI-Fellow-Africa_B029999"
    assert items[0]["location"] == "Abuja, Nigeria"


def test_parse_reliefweb_v2_response():
    mock_payload = {
        "data": [
            {
                "id": "4123456",
                "fields": {
                    "title": "Applied AI & Digital Cloud Fellow (West Africa)",
                    "url": "https://reliefweb.int/job/4123456/applied-ai-fellow",
                    "date": {"closing": "2027-01-20T00:00:00+00:00"},
                    "country": [{"name": "Nigeria"}],
                    "source": [{"name": "UNDP"}],
                    "body": "Join our digital public goods team in Nigeria to build AI decision-support tools.",
                },
            },
            {
                "id": "4123457",
                "fields": {
                    "title": "Fleet Driver",
                    "url": "https://reliefweb.int/job/4123457/fleet-driver",
                    "date": {"closing": "2027-01-20T00:00:00+00:00"},
                    "country": [{"name": "Nigeria"}],
                    "source": [{"name": "INGO"}],
                    "body": "Drive field vehicles.",
                },
            },
        ]
    }
    items = parse_reliefweb_v2_response(
        mock_payload,
        source_id="reliefweb_v2_jobs",
        now=datetime(2026, 12, 9, tzinfo=timezone.utc),
    )
    assert len(items) == 1
    assert items[0]["organization"] == "UNDP"
    assert items[0]["deadline"] == "2027-01-20"
    assert "Nigeria" in items[0]["location"]


def test_parse_rss_fellowships_xml_filters_tech_and_expired():
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Opportunities For Africans</title>
        <item>
          <title>Africa Applied AI &amp; Cloud Technology Fellowship 2027</title>
          <link>https://example.org/africa-ai-fellowship-2027</link>
          <description>Open to engineers in Nigeria and Africa. Deadline: January 15, 2027.</description>
          <pubDate>Tue, 08 Dec 2026 10:00:00 +0000</pubDate>
        </item>
        <item>
          <title>Creative Writing Literary Fellowship 2027</title>
          <link>https://example.org/writing-fellowship</link>
          <description>Poetry and fiction writers across Africa. Deadline: January 20, 2027.</description>
        </item>
        <item>
          <title>Expired AI Data Fellowship 2026</title>
          <link>https://example.org/expired-ai-fellowship</link>
          <description>Open to Nigeria. Deadline: November 1, 2026.</description>
        </item>
      </channel>
    </rss>
    """
    items = parse_rss_fellowships_xml(
        rss_xml,
        organization="Opportunities for Africans",
        source_id="opportunities_for_africans_rss",
        now=datetime(2026, 12, 9, tzinfo=timezone.utc),
    )
    assert len(items) == 1
    assert items[0]["title"] == "Africa Applied AI & Cloud Technology Fellowship 2027"
    assert items[0]["deadline"] == "2027-01-15"


# ============================================================================
# 4. Milestone Re-Alerting Without Daily Spam (Review Focus #4)
# ============================================================================

def test_milestone_alert_deduplication_30d_14d_quiet_7d(tmp_path):
    sources_path = tmp_path / "fellowship-sources.json"
    history_path = tmp_path / "fellowship_history.json"

    sources_payload = {
        "schema_version": 1,
        "tier_a_feeds": [],
        "tier_b_watchlist": [
            {
                "slug": "test_africa_ai_fellowship",
                "title": "Africa AI Public Infrastructure Fellowship",
                "organization": "Open Civic AI",
                "url": "https://example.org/fellowship",
                "deadline": "2027-01-20",
                "location": "Lagos, Nigeria / Global Remote",
                "eligibility": "Open to Nigeria and global remote builders.",
                "summary": "Build open AI tools.",
                "tags": ["ai", "nigeria"],
            },
            {
                "slug": "expired_fellowship",
                "title": "Past Cohort Fellowship",
                "organization": "Old Org",
                "url": "https://example.org/old",
                "deadline": "2026-11-01",
                "location": "Global Remote",
                "eligibility": "Global Remote",
                "summary": "Already closed.",
                "tags": ["ai"],
            },
        ],
    }
    sources_path.write_text(json.dumps(sources_payload), encoding="utf-8")

    # Day 14 before 2027-01-20 is 2027-01-06 -> must alert once with milestone "14d"
    day14 = datetime(2027, 1, 6, 8, 0, tzinfo=timezone.utc)
    res_d14 = fetch_fellowships(
        sources_path=sources_path,
        history_path=history_path,
        offline_mode=True,
        now=day14,
    )
    assert len(res_d14["active"]) == 1  # expired fellowship excluded
    assert len(res_d14["alerts"]) == 1
    assert res_d14["alerts"][0].slug == "test_africa_ai_fellowship"
    assert res_d14["alerts"][0].days_remaining == 14
    assert res_d14["alerts"][0].alert_milestone == "14d"

    record_fellowship_alerts(res_d14["alerts"], history_path=history_path, now=day14)

    # Day 13 (2027-01-07) -> still inside 14d bucket, MUST stay quiet (no daily spam!)
    day13 = datetime(2027, 1, 7, 8, 0, tzinfo=timezone.utc)
    res_d13 = fetch_fellowships(
        sources_path=sources_path,
        history_path=history_path,
        offline_mode=True,
        now=day13,
    )
    assert len(res_d13["active"]) == 1
    assert len(res_d13["alerts"]) == 0

    # Day 7 (2027-01-13) -> enters 7d milestone, MUST re-alert once!
    day7 = datetime(2027, 1, 13, 8, 0, tzinfo=timezone.utc)
    res_d7 = fetch_fellowships(
        sources_path=sources_path,
        history_path=history_path,
        offline_mode=True,
        now=day7,
    )
    assert len(res_d7["alerts"]) == 1
    assert res_d7["alerts"][0].days_remaining == 7
    assert res_d7["alerts"][0].alert_milestone == "7d"

    record_fellowship_alerts(res_d7["alerts"], history_path=history_path, now=day7)

    # Day 6 (2027-01-14) -> already alerted for 7d, stays quiet!
    day6 = datetime(2027, 1, 14, 8, 0, tzinfo=timezone.utc)
    res_d6 = fetch_fellowships(
        sources_path=sources_path,
        history_path=history_path,
        offline_mode=True,
        now=day6,
    )
    assert len(res_d6["alerts"]) == 0


def test_compute_deadline_milestone_boundaries():
    assert compute_deadline_milestone(-1) is None
    assert compute_deadline_milestone(0) == "7d"
    assert compute_deadline_milestone(7) == "7d"
    assert compute_deadline_milestone(8) == "14d"
    assert compute_deadline_milestone(14) == "14d"
    assert compute_deadline_milestone(15) == "30d"
    assert compute_deadline_milestone(30) == "30d"
    assert compute_deadline_milestone(45, is_new=True) == "new"
    assert compute_deadline_milestone(45, is_new=False) is None


# ============================================================================
# 5. Packet Generation & Grounding Integrity Tests
# ============================================================================

def test_generate_fellowship_packet_mozilla_and_integrity(tmp_path):
    profile = load_profile()
    res = fetch_fellowships(
        sources_path=DEFAULT_FELLOWSHIP_SOURCES_PATH,
        history_path=tmp_path / "fellowship_history.json",
        offline_mode=True,
        now=datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc),
    )
    mozilla = next(f for f in res["active"] if f.slug == "mozilla_foundation_fellowship_2027")

    out_dir = tmp_path / "Mozilla_Foundation_Fellowship_2027"
    packet = generate_fellowship_packet(profile, mozilla, out_dir, use_llm=False)

    assert packet["fact_judge_passed"] is True
    for key in ("cv_md", "cv_docx", "cv_pdf", "sop_md", "sop_docx", "sop_pdf", "portal_guide_md"):
        p = Path(packet["files"][key])
        assert p.is_file(), f"Missing generated file {key}: {p}"

    # Verify binary headers
    for pdf_key in ("cv_pdf", "sop_pdf"):
        raw_pdf = Path(packet["files"][pdf_key]).read_bytes()
        assert raw_pdf.startswith(b"%PDF"), f"{pdf_key} does not start with %PDF"
        assert len(raw_pdf) > 1000

    for docx_key in ("cv_docx", "sop_docx"):
        docx_path = Path(packet["files"][docx_key])
        raw_docx = docx_path.read_bytes()
        assert raw_docx.startswith(b"PK"), f"{docx_key} does not start with PK"
        with zipfile.ZipFile(docx_path, "r") as zf:
            xml_text = zf.read("word/document.xml").decode("utf-8", errors="ignore")
            assert "mailto:" not in xml_text.lower(), f"mailto: leaked in {docx_key}"
            assert "credly.com" not in xml_text.lower()

    # Verify SSOT fidelity on CV & SOP Markdown
    cv_md = Path(packet["files"]["cv_md"]).read_text(encoding="utf-8")
    sop_md = Path(packet["files"]["sop_md"]).read_text(encoding="utf-8")
    guide_md = Path(packet["files"]["portal_guide_md"]).read_text(encoding="utf-8")

    assert "+2348130004114" in cv_md
    assert "October 2021 – July 31, 2026" in cv_md
    assert "December 8, 2025 – Present" in cv_md
    assert "---\n\n---" not in cv_md
    assert "--" not in sop_md.replace("---", "")
    assert "credly.com" not in (cv_md + sop_md + guide_md).lower()
    assert "wireshark" not in (cv_md + sop_md + guide_md).lower()
    assert "mitre att&ck" not in (cv_md + sop_md + guide_md).lower()
    assert "Slum & Rural Health Initiative" in guide_md
    assert "https://mzl.la/fellowshipsLOI" in guide_md
    assert "December 17, 2026" in guide_md
    assert packet["pages"]["cv"] <= 2, f"Mozilla CV exceeded 2 pages: {packet['pages']['cv']}"


def test_generate_fellowship_packet_openai_and_integrity(tmp_path):
    profile = load_profile()
    res = fetch_fellowships(
        sources_path=DEFAULT_FELLOWSHIP_SOURCES_PATH,
        history_path=tmp_path / "fellowship_history.json",
        offline_mode=True,
        now=datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc),
    )
    openai_f = next(f for f in res["active"] if f.slug == "openai_foundation_fellowship_2027")

    out_dir = tmp_path / "OpenAI_Foundation_Fellowship_2027"
    packet = generate_fellowship_packet(profile, openai_f, out_dir, use_llm=False)

    assert packet["fact_judge_passed"] is True, f"OpenAI packet Fact Judge errors: {packet['errors']}"
    for pdf_key in ("cv_pdf", "sop_pdf"):
        raw_pdf = Path(packet["files"][pdf_key]).read_bytes()
        assert raw_pdf.startswith(b"%PDF")
    for docx_key in ("cv_docx", "sop_docx"):
        docx_path = Path(packet["files"][docx_key])
        assert docx_path.read_bytes().startswith(b"PK")
        with zipfile.ZipFile(docx_path, "r") as zf:
            xml_text = zf.read("word/document.xml").decode("utf-8", errors="ignore")
            assert "mailto:" not in xml_text.lower()
            assert "credly.com" not in xml_text.lower()

    guide_md = Path(packet["files"]["portal_guide_md"]).read_text(encoding="utf-8")
    assert "January 6, 2027" in guide_md
    assert "Clinton Health Access Initiative" in guide_md
    assert "GiveDirectly" in guide_md
    assert "https://fellowship.sites.openaifoundation.org/" in guide_md
    assert packet["pages"]["cv"] <= 2, f"OpenAI CV exceeded 2 pages: {packet['pages']['cv']}"


def test_generate_fellowship_packet_fixture_isolation_for_synthetic_candidate(tmp_path):
    synthetic_profile = load_profile_from_dict({
        "candidate": {
            "fullName": "Taylor Example",
            "email": "taylor@example.com",
            "phone": "+1-555-0100",
            "location": "Nairobi, Kenya",
            "education": {
                "degree": "B.Sc. Computer Science",
                "institution": "Example University",
                "period": "2018 - 2022",
            },
            "certifications": [],
        },
        "skillsMatrix": {
            "cloudArchitecture": ["AWS Lambda", "Python"],
        },
        "experience": [
            {
                "company": "Example Civic Lab",
                "role": "Software Engineer",
                "location": "Nairobi, Kenya",
                "period": "2022 - Present",
                "bullets": ["Built Python data pipelines for community health reporting."],
            }
        ],
    })
    fellowship = FellowshipOpportunity(
        slug="sample_fellowship",
        title="Sample Public AI Fellowship",
        organization="Sample Foundation",
        url="https://example.org/fellowship",
        deadline="2027-02-01",
        days_remaining=54,
        location="Global Remote",
        eligibility_reason="Global Remote eligible",
        source="tier_b_watchlist",
        summary="Public-interest AI fellowship.",
        alert_milestone="new",
        tags=["ai"],
    )
    out_dir = tmp_path / "Sample_Fellowship"
    packet = generate_fellowship_packet(synthetic_profile, fellowship, out_dir, use_llm=False)

    cv_md = Path(packet["files"]["cv_md"]).read_text(encoding="utf-8")
    sop_md = Path(packet["files"]["sop_md"]).read_text(encoding="utf-8")
    assert "Taylor Example" in cv_md
    assert "Example Civic Lab" in cv_md
    # Must NOT leak John's personal SSOT facts into synthetic fixtures
    assert "Aniekwe" not in cv_md
    assert "GVOC" not in cv_md
    assert "TeKnowledge" not in sop_md
