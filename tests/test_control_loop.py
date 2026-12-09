"""
Hermetic TDD tests for Career Platform V2 Task 1:
- SSOT enrichment (`data/profile-data.json`)
- Declarative goal contract (`config/goal_contract.json`)
- Deterministic control loop (`scheduler/control_loop.py`)
- Dry-run isolation & non-inflated tailoring rubric (`scheduler/self_learning.py`)
- Fact Judge v2 tiered allowlist (`tailoring/llm_tailor.py`)
"""

from __future__ import annotations

import datetime
import io
import json
import zipfile
from pathlib import Path

import pytest

from ingestion.parser import load_profile
from scheduler.control_loop import (
    DEFAULT_GOAL_CONTRACT_PATH,
    build_admin_status,
    load_goal_contract,
    render_daily_control_report,
    run_ci_guard,
    validate_pre_dispatch_artifacts,
)
from scheduler.self_learning import (
    evaluate_goal_alignment,
    get_adaptive_discovery_plan,
    load_learning_state,
    record_daily_run_and_learn,
)
from tailoring.llm_tailor import verify_grounded_text


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _make_minimal_docx_bytes(document_xml_body: str = "<w:p><w:r><w:t>Clean CV</w:t></w:r></w:p>") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8"?><w:document><w:body>{document_xml_body}</w:body></w:document>',
        )
    return buf.getvalue()


def _sample_ats_telemetry() -> dict:
    return {
        "greenhouse": {"scanned": 40, "live_200": 22, "title_matched": 80, "eligible": 12, "rate_limited": 0, "elapsed_sec": 25.0, "stopped_reason": "completed"},
        "lever": {"scanned": 30, "live_200": 15, "title_matched": 12, "eligible": 2, "rate_limited": 0, "elapsed_sec": 20.0, "stopped_reason": "completed"},
        "ashby": {"scanned": 40, "live_200": 32, "title_matched": 95, "eligible": 16, "rate_limited": 0, "elapsed_sec": 22.0, "stopped_reason": "completed"},
        "smartrecruiters": {"scanned": 40, "live_200": 35, "title_matched": 10, "eligible": 0, "rate_limited": 0, "elapsed_sec": 18.0, "stopped_reason": "completed"},
        "workable": {"scanned": 40, "live_200": 10, "title_matched": 14, "eligible": 0, "rate_limited": 0, "elapsed_sec": 20.0, "stopped_reason": "completed"},
        "personio": {"scanned": 40, "live_200": 24, "title_matched": 40, "eligible": 4, "rate_limited": 0, "elapsed_sec": 19.0, "stopped_reason": "completed"},
    }


class TestProfileSSOTEnrichment:
    def test_profile_canonical_facts_and_typo_fix(self):
        raw = json.loads((PROJECT_ROOT / "data" / "profile-data.json").read_text(encoding="utf-8"))
        assert raw["candidate"]["phone"] == "+2348130004114"

        exp_by_company = {e["company"]: e for e in raw["experience"]}
        assert exp_by_company["TeKnowledge"]["period"] == "October 2021 – July 31, 2026"
        assert exp_by_company["GVOC"]["period"] == "December 8, 2025 – Present"
        assert exp_by_company["Access Bank Plc"]["titles"]["support"] == "IT Operations Specialist"
        assert "IT Operation Specialist" not in json.dumps(raw)

    def test_profile_projects_pursuing_skills_and_fellowship_track(self):
        raw = json.loads((PROJECT_ROOT / "data" / "profile-data.json").read_text(encoding="utf-8"))

        # Projects
        projects = raw.get("projects", [])
        assert isinstance(projects, list) and len(projects) >= 2
        repo_urls = [p.get("repo_url", "") for p in projects]
        assert any("Nice-Major/NovaPay" in u for u in repo_urls)
        assert any("Nice-Major/sre-assessment" in u for u in repo_urls)
        for p in projects:
            for key in ("name", "repo_url", "role_context", "description", "technologies"):
                assert p.get(key), f"Project missing required key '{key}'"

        # Pursuing skills separated cleanly from core skillsMatrix
        pursuing = raw.get("pursuingSkills", [])
        assert isinstance(pursuing, list)
        pursuing_lower = " ".join(pursuing).lower()
        for expected in ("wireshark", "tcpdump", "netflow", "edr", "mitre att&ck", "siem", "ids/ips", "nist sp 800-61"):
            assert expected in pursuing_lower, f"Missing '{expected}' in pursuingSkills"

        core_skills_text = " ".join(
            item for cat in raw["skillsMatrix"] for item in cat.get("items", [])
        ).lower()
        for unverified in ("wireshark", "tcpdump", "netflow", "mitre att&ck", "nist sp 800-61", "siem", "ids/ips"):
            assert unverified not in core_skills_text, f"Unverified CyberOps topic '{unverified}' still in core skillsMatrix"
        # Verified IAM / Zero-Trust / Key Vault / CVSS / Observability preserved
        for verified in ("iam", "zero-trust", "key vault", "cvss", "observability"):
            assert verified in core_skills_text, f"Verified skill '{verified}' missing from core skillsMatrix"

        # Fellowship track
        ft = raw.get("fellowshipTrack", {})
        for key in ("headline", "summary", "themes", "targetPrograms"):
            assert ft.get(key), f"fellowshipTrack missing '{key}'"

        # Parser loads cleanly without breaking CandidateProfile
        profile = load_profile(PROJECT_ROOT / "data" / "profile-data.json")
        assert len(profile.projects) >= 2
        assert profile.candidate.phone == "+2348130004114"


class TestGoalContractAndControlLoop:
    def test_load_goal_contract_has_all_8_goals(self):
        contract = load_goal_contract(PROJECT_ROOT / DEFAULT_GOAL_CONTRACT_PATH)
        assert contract["schema_version"] == 1
        goals = contract["goals"]
        assert len(goals) == 8
        ids = [g["id"] for g in goals]
        assert ids == [f"G{i}" for i in range(1, 9)]
        for g in goals:
            assert g["status"] in {"implemented", "partial", "pending"}
            assert isinstance(g["owner_modules"], list) and g["owner_modules"]
            assert isinstance(g["invariants"], list) and g["invariants"]
            assert isinstance(g["thresholds"], dict)

    def test_load_goal_contract_rejects_missing_and_invalid(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_goal_contract(tmp_path / "missing.json")

        bad_schema = tmp_path / "bad_schema.json"
        bad_schema.write_text(json.dumps({"schema_version": 99, "goals": []}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_goal_contract(bad_schema)

        bad_status = json.loads((PROJECT_ROOT / DEFAULT_GOAL_CONTRACT_PATH).read_text(encoding="utf-8"))
        bad_status["goals"][0]["status"] = "unknown_status"
        bad_status_path = tmp_path / "bad_status.json"
        bad_status_path.write_text(json.dumps(bad_status), encoding="utf-8")
        with pytest.raises(ValueError):
            load_goal_contract(bad_status_path)

    def test_run_ci_guard_passes_on_repository(self):
        result = run_ci_guard(PROJECT_ROOT)
        assert result["passed"] is True, f"CI guard failed: {result['failures']}"
        assert result["failures"] == []
        assert len(result["checks"]) >= 3

    def test_run_ci_guard_catches_credly_and_broken_cv_artifacts(self, tmp_path):
        # Copy valid contract and profile into tmp_path
        (tmp_path / "config").mkdir()
        (tmp_path / "data" / "templates" / "roles").mkdir(parents=True)
        (tmp_path / "assets" / "cv").mkdir(parents=True)

        (tmp_path / "config" / "goal_contract.json").write_text(
            (PROJECT_ROOT / "config" / "goal_contract.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        (tmp_path / "data" / "profile-data.json").write_text(
            (PROJECT_ROOT / "data" / "profile-data.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        # Inject Credly link in a template + broken PDF + DOCX with mailto leak
        (tmp_path / "data" / "templates" / "roles" / "bad.json").write_text(
            json.dumps({"template_id": "bad", "summary": "See https://credly.com/users/fake"}),
            encoding="utf-8",
        )
        (tmp_path / "assets" / "cv" / "corrupt.pdf").write_bytes(b"NOT_A_PDF_HEADER")
        (tmp_path / "assets" / "cv" / "mailto_leak.docx").write_bytes(
            _make_minimal_docx_bytes("<w:p><w:r><w:t>user@example.com (mailto:user@example.com)</w:t></w:r></w:p>")
        )

        result = run_ci_guard(tmp_path)
        assert result["passed"] is False
        joined = " ".join(result["failures"]).lower()
        assert "credly" in joined
        assert "corrupt.pdf" in joined or "%pdf" in joined
        assert "mailto" in joined

    def test_validate_pre_dispatch_artifacts_headers_and_size(self):
        good_pdf = ("John_CV.pdf", b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n")
        good_docx = ("John_CV.docx", _make_minimal_docx_bytes())

        ok, errs = validate_pre_dispatch_artifacts([good_pdf, good_docx], max_mb=10.0)
        assert ok is True, f"Unexpected errors: {errs}"
        assert errs == []

        # Bad PDF header
        ok_bad_pdf, errs_pdf = validate_pre_dispatch_artifacts([("bad.pdf", b"<html>not pdf</html>")])
        assert ok_bad_pdf is False
        assert any("%PDF" in e or "pdf" in e.lower() for e in errs_pdf)

        # Bad DOCX header
        ok_bad_docx, errs_docx = validate_pre_dispatch_artifacts([("bad.docx", b"plain text")])
        assert ok_bad_docx is False
        assert any("PK" in e or "docx" in e.lower() for e in errs_docx)

        # Over size cap
        oversized = ("big.pdf", b"%PDF-1.4\n" + (b"0" * (2 * 1024 * 1024)))
        ok_size, errs_size = validate_pre_dispatch_artifacts([oversized], max_mb=1.0)
        assert ok_size is False
        assert any("size" in e.lower() or "mb" in e.lower() for e in errs_size)

        # DOCX with mailto leak or Credly URL
        bad_docx = (
            "leak.docx",
            _make_minimal_docx_bytes(
                "<w:p><w:r><w:t>user@example.com (mailto:user@example.com) https://credly.com/u/x</w:t></w:r></w:p>"
            ),
        )
        ok_leak, errs_leak = validate_pre_dispatch_artifacts([bad_docx])
        assert ok_leak is False
        joined_leak = " ".join(errs_leak).lower()
        assert "mailto" in joined_leak and "credly" in joined_leak

    def test_render_daily_control_report_dry_run_badge(self, tmp_path):
        contract = load_goal_contract(PROJECT_ROOT / DEFAULT_GOAL_CONTRACT_PATH)
        report = render_daily_control_report(
            run_snapshot={"date": "2026-12-09", "dry_run": True},
            learning_res={"dry_run": True, "goal_scorecard": {"overall_score": 80.0, "grade": "B", "goals": {}}, "next_adaptive_policy": {}},
            contract=contract,
            output_dir=tmp_path,
        )
        assert report["dry_run"] is True
        assert "[DRY-RUN]" in report["markdown"]
        status_json = json.loads(Path(report["admin_status_path"]).read_text(encoding="utf-8"))
        assert status_json["dry_run"] is True
        assert status_json["mode_badge"] == "[DRY-RUN]"

    def test_build_admin_status_and_render_daily_control_report(self, tmp_path):
        state_dir = tmp_path / "state"
        state_dir.mkdir(parents=True)
        contract = load_goal_contract(PROJECT_ROOT / DEFAULT_GOAL_CONTRACT_PATH)

        learning_res = record_daily_run_and_learn(
            state_path=state_dir / "learning_state.json",
            run_snapshot={
                "date": "2026-12-09",
                "dry_run": False,
                "eligible_count": 18,
                "emailed_count": 5,
                "unique_companies_emailed": 5,
                "scored_count": 10,
                "top_score": 92.0,
                "score_spread": 18.0,
                "tailored_count": 4,
                "avg_cover_letter_words": 305.0,
                "missing_skills_today": ["Go"],
                "ats_telemetry": _sample_ats_telemetry(),
                "llm_telemetry": {"llm_succeeded": 0, "fact_judge_rejections": 0},
            },
            output_dir=tmp_path,
            now_utc=datetime.datetime(2026, 12, 9, 6, 52, 0, tzinfo=datetime.timezone.utc),
        )

        report = render_daily_control_report(
            run_snapshot={"date": "2026-12-09", "dry_run": False},
            learning_res=learning_res,
            contract=contract,
            output_dir=tmp_path,
        )
        assert Path(report["report_path"]).is_file()
        assert Path(report["admin_status_path"]).is_file()
        assert "[LIVE]" in report["markdown"]
        assert "G1" in report["markdown"] and "G8" in report["markdown"]

        status = build_admin_status(PROJECT_ROOT, state_dir)
        assert status["goal_summary"]["total"] == 8
        assert status["learning"]["live_runs_count"] == 1
        assert status["learning"]["dry_runs_count"] == 0
        assert status["ci_guard"]["passed"] is True


class TestSelfLearningDryRunIsolationAndRubric:
    def test_dry_run_never_pollutes_live_state_gaps_or_policy(self, tmp_path):
        state_path = tmp_path / "state" / "learning_state.json"

        # Seed 1 live run first
        live_res = record_daily_run_and_learn(
            state_path=state_path,
            run_snapshot={
                "date": "2026-12-08",
                "dry_run": False,
                "eligible_count": 20,
                "emailed_count": 5,
                "unique_companies_emailed": 5,
                "scored_count": 10,
                "top_score": 93.0,
                "score_spread": 16.0,
                "tailored_count": 5,
                "avg_cover_letter_words": 300.0,
                "missing_skills_today": ["Go"],
                "ats_telemetry": _sample_ats_telemetry(),
                "llm_telemetry": {"llm_succeeded": 5, "fact_judge_rejections": 0},
            },
            output_dir=tmp_path,
            now_utc=datetime.datetime(2026, 12, 8, 6, 50, 0, tzinfo=datetime.timezone.utc),
        )
        before = load_learning_state(state_path)
        assert len(before["live_runs"]) == 1
        assert len(before["runs"]) == 1
        assert len(before["dry_runs"]) == 0

        # Execute dry-run with hostile zero-yield telemetry & bogus skill gap
        dry_res = record_daily_run_and_learn(
            state_path=state_path,
            run_snapshot={
                "date": "2026-12-09",
                "dry_run": True,
                "eligible_count": 0,
                "emailed_count": 0,
                "unique_companies_emailed": 0,
                "scored_count": 0,
                "top_score": 0.0,
                "score_spread": 0.0,
                "tailored_count": 0,
                "missing_skills_today": ["DRY_RUN_POLLUTION_SKILL"],
                "ats_telemetry": {
                    "ashby": {"scanned": 40, "live_200": 0, "title_matched": 0, "eligible": 0, "rate_limited": 99, "elapsed_sec": 10.0}
                },
                "llm_telemetry": {"llm_succeeded": 0, "fact_judge_rejections": 0},
            },
            dry_run=True,
            output_dir=tmp_path,
            now_utc=datetime.datetime(2026, 12, 9, 12, 0, 0, tzinfo=datetime.timezone.utc),
        )
        assert "[DRY-RUN]" in dry_res["report_markdown"]

        after = load_learning_state(state_path)
        assert len(after["live_runs"]) == 1
        assert len(after["runs"]) == 1
        assert len(after["dry_runs"]) == 1
        assert "DRY_RUN_POLLUTION_SKILL" not in after["skill_gap_days"]
        assert after["skill_gap_days"] == before["skill_gap_days"]
        assert after["provider_stats"] == before["provider_stats"]
        assert after["adaptive_policy"] == before["adaptive_policy"]
        assert live_res["next_adaptive_policy"]["boards_by_provider"] == after["adaptive_policy"]["boards_by_provider"]

        # Bandit must ignore dry_runs
        plan = get_adaptive_discovery_plan(after, default_boards=40)
        assert plan["boards_by_provider"]["ashby"] > plan["boards_by_provider"]["workable"]

    def test_legacy_learning_state_migrates_live_and_dry_runs(self, tmp_path):
        state_path = tmp_path / "learning_state.json"
        state_path.write_text(
            json.dumps({
                "schema_version": 1,
                "runs": [
                    {"date": "2026-12-01", "dry_run": False, "eligible_count": 12},
                    {"date": "2026-12-02", "dry_run": True, "eligible_count": 0},
                ],
            }),
            encoding="utf-8",
        )
        state = load_learning_state(state_path)
        assert len(state["live_runs"]) == 1
        assert len(state["runs"]) == 1
        assert len(state["dry_runs"]) == 1

    def test_deterministic_only_tailoring_capped_at_20_of_25(self):
        base_snapshot = {
            "dry_run": False,
            "eligible_count": 25,
            "emailed_count": 5,
            "unique_companies_emailed": 5,
            "scored_count": 10,
            "top_score": 95.0,
            "score_spread": 18.0,
            "tailored_count": 5,
            "avg_cover_letter_words": 310.0,
            "delivery": {"minutes_from_0800_wat": -10, "wat_timestamp": "2026-12-09 07:50:00 WAT"},
        }
        det_card = evaluate_goal_alignment({
            **base_snapshot,
            "llm_telemetry": {"llm_succeeded": 0, "fact_judge_rejections": 0},
        })
        assert det_card["goals"]["g3_tailoring_quality"]["score"] <= 20.0
        assert det_card["goals"]["g3_tailoring_quality"]["score"] == 20.0
        assert det_card["overall_score"] == 95.0

        llm_card = evaluate_goal_alignment({
            **base_snapshot,
            "llm_telemetry": {"llm_succeeded": 5, "fact_judge_rejections": 0},
        })
        assert llm_card["goals"]["g3_tailoring_quality"]["score"] == 25.0
        assert llm_card["overall_score"] == 100.0


@pytest.fixture(scope="module")
def ssot_profile():
    return load_profile(PROJECT_ROOT / "data" / "profile-data.json")


class TestFactJudgeV2TieredAllowlist:
    def test_blocks_unheld_certifications_and_allows_held_or_jd_only(self, ssot_profile):
        profile = ssot_profile
        # Claiming unheld certs must fail
        for bad_text in (
            "I am CKA and AZ-104 certified with AWS and Azure experience.",
            "Holding CISSP and GCP ACE credentials, I design secure cloud systems.",
            "I earned CKAD and AZ-305 certifications to complement my KCNA.",
        ):
            ok, errs = verify_grounded_text(bad_text, profile, job_text="Cloud Engineer role")
            assert ok is False, f"Expected failure for unheld cert claim: {bad_text}"
            assert errs

        # Claiming SOC 2 ownership even when SOC 2 is in JD must fail
        ok_soc2_claim, errs_soc2 = verify_grounded_text(
            "I achieved SOC 2 certification at GVOC for our cloud environment.",
            profile,
            job_text="We need an engineer to support our SOC 2 compliance roadmap.",
        )
        assert ok_soc2_claim is False
        assert any("soc 2" in e.lower() for e in errs_soc2)

        # Held certs pass
        ok_held, errs_held = verify_grounded_text(
            "I hold active KCNA and AWS Certified Solutions Architect – Associate credentials.",
            profile,
            job_text="Cloud Engineer role",
        )
        assert ok_held is True, f"Unexpected errors for held certs: {errs_held}"

        # JD-only phrasing referencing employer roadmap/requirements passes when in job_text
        ok_jd, errs_jd = verify_grounded_text(
            "My DevSecOps governance and IAM controls align well with your team's SOC 2 compliance roadmap.",
            profile,
            job_text="We need a DevSecOps Engineer to support our SOC 2 compliance roadmap.",
        )
        assert ok_jd is True, f"Unexpected errors for JD-only phrasing: {errs_jd}"

    def test_pursuing_skills_require_explicit_qualifier(self, ssot_profile):
        profile = ssot_profile
        # Claiming Wireshark / MITRE ATT&CK as production experience MUST fail
        ok_bad, errs_bad = verify_grounded_text(
            "In production, I led Wireshark packet analysis and MITRE ATT&CK threat hunting with SIEM alerts.",
            profile,
            job_text="Security Engineer role",
        )
        assert ok_bad is False
        joined = " ".join(errs_bad).lower()
        assert "wireshark" in joined or "mitre" in joined

        # Qualified as pursuing / training / studying / in progress MUST pass
        ok_good, errs_good = verify_grounded_text(
            "I am currently pursuing Cisco CyberOps Associate training covering Wireshark, MITRE ATT&CK, and SIEM workflows.",
            profile,
            job_text="Security Engineer role",
        )
        assert ok_good is True, f"Unexpected errors for qualified pursuing skills: {errs_good}"

    def test_project_tools_attribution_novapay_vs_gvoc_and_teknowledge(self, ssot_profile):
        profile = ssot_profile
        # Attributing AWS SAM / DynamoDB to NovaPay MUST pass
        ok_novapay, errs_novapay = verify_grounded_text(
            "In my NovaPay public repository, I architected a serverless payment platform using AWS SAM, API Gateway, and DynamoDB PITR.",
            profile,
            job_text="Serverless Cloud Engineer",
        )
        assert ok_novapay is True, f"Unexpected errors for NovaPay attribution: {errs_novapay}"

        # Separate clauses: GVOC + AKS, NovaPay + AWS SAM/DynamoDB MUST pass
        ok_dual, errs_dual = verify_grounded_text(
            "At GVOC I operated AKS, and in my NovaPay project I built AWS SAM and DynamoDB.",
            profile,
            job_text="Cloud Engineer",
        )
        assert ok_dual is True, f"Unexpected errors for dual-clause attribution: {errs_dual}"

        # Attributing Elastic Stack / OpenTelemetry to sre-assessment MUST pass
        ok_sre, errs_sre = verify_grounded_text(
            "In my sre-assessment project, I deployed OpenTelemetry and Elastic Stack observability on AKS.",
            profile,
            job_text="SRE Engineer",
        )
        assert ok_sre is True, f"Unexpected errors for sre-assessment attribution: {errs_sre}"

        # Misattributing AWS SAM / DynamoDB to GVOC MUST fail
        ok_gvoc_bad, errs_gvoc = verify_grounded_text(
            "At GVOC, I engineered serverless APIs with AWS SAM and DynamoDB.",
            profile,
            job_text="Serverless Cloud Engineer",
        )
        assert ok_gvoc_bad is False
        assert any("gvoc" in e.lower() or "novapay" in e.lower() or "project" in e.lower() for e in errs_gvoc)

        # Misattributing Elastic Stack / OpenTelemetry to TeKnowledge MUST fail
        ok_tek_bad, errs_tek = verify_grounded_text(
            "At TeKnowledge, I operated Elastic Stack and OpenTelemetry pipelines for enterprise customers.",
            profile,
            job_text="SRE Engineer",
        )
        assert ok_tek_bad is False
        assert any("teknowledge" in e.lower() or "sre-assessment" in e.lower() or "project" in e.lower() for e in errs_tek)
