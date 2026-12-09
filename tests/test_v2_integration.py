"""
Integration & Verification Test Suite for Career Platform V2 Task 6 (Ops, CLI, Cron & Cleanup).
Module: tests.test_v2_integration

Covers:
1. Daily dispatch pipeline integration:
   - `verify_opportunities(..., drop_inactive=True)`
   - WAT-date default idempotency (`compute_wat_delivery_metrics()["wat_date"]`)
   - AI Fellowship integration (top digest section, <= 1 auto-attached urgent packet inside 5-pkg/10MB cap,
     `record_fellowship_alerts` only on live runs)
   - Pre-dispatch artifact guard (`validate_pre_dispatch_artifacts`)
   - Unified daily control report + `output/state/admin_status.json` generation
2. Digest top AI Fellowships section (HTML inline CSS + plain text + backward compatibility).
3. CLI subcommands: `status`, `check --mode ci|runtime`, `fellowships [--tailor]`.
4. GitHub Actions workflow (`daily_dispatch.yml`), Cloudflare Workers Cron (`infra/cloudflare-cron/`),
   cleanup runbook (`docs/PLATFORM_CLEANUP_RUNBOOK.md`), PowerShell scheduler, and stale-dir cleanup.
"""

from __future__ import annotations

import datetime
import json
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any, Dict, List

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cli.main import run_cli
from discovery.fellowships import FellowshipOpportunity
from dispatch.digest import build_digest_email, format_digest_html, format_digest_text
from ingestion.parser import load_profile
from scheduler import daily_dispatch
from scheduler.control_loop import load_goal_contract


def _sample_fellowship(
    slug: str = "mozilla_foundation_fellowship_2027",
    days_remaining: int = 8,
    milestone: str = "14d",
) -> FellowshipOpportunity:
    return FellowshipOpportunity(
        slug=slug,
        title="Mozilla Foundation Fellowship (2027-2028)",
        organization="Mozilla Foundation",
        url="https://www.mozillafoundation.org/en/what-we-do/grantmaking/fellowship/2027-call-for-applications/",
        apply_url="https://mzl.la/fellowshipsLOI",
        deadline="2026-12-17",
        days_remaining=days_remaining,
        location="Global Remote / Nigeria Embedded Host",
        eligibility_reason="Eligible: Nigeria/Lagos/Abuja explicitly included.",
        source="tier_b_watchlist",
        summary="12-month fellowship for builders advancing sovereign AI and public-interest infrastructure.",
        alert_milestone=milestone,
        tags=["ai", "fellowship", "open-source"],
    )


class TestDigestFellowshipSection:
    """Verifies top AI Fellowships section and backward compatibility in dispatch/digest.py."""

    def test_digest_html_and_text_render_top_fellowships_section(self):
        fellow = _sample_fellowship()
        setattr(fellow, "attached_cv_filename", "John_Victor_Aniekwe_Mozilla_CV.pdf")
        setattr(fellow, "attached_sop_filename", "John_Victor_Aniekwe_Mozilla_SOP.pdf")

        html_out = format_digest_html([], fellowships=[fellow], date_str="2026-12-09")
        text_out = format_digest_text([], fellowships=[fellow], date_str="2026-12-09")

        assert "AI Fellowships &amp; Public-Interest Grants" in html_out
        assert "<link" not in html_out
        assert "Mozilla Foundation Fellowship (2027-2028)" in html_out
        assert "14d alert" in html_out
        assert "John_Victor_Aniekwe_Mozilla_CV.pdf" in html_out
        assert "https://mzl.la/fellowshipsLOI" in html_out

        assert "AI FELLOWSHIPS & PUBLIC-INTEREST GRANTS" in text_out
        assert "Mozilla Foundation Fellowship (2027-2028)" in text_out
        assert "[14D ALERT]" in text_out
        assert "https://mzl.la/fellowshipsLOI" in text_out

    def test_build_digest_email_accepts_fellowships_and_remains_backward_compatible(self):
        fellow = _sample_fellowship()
        msg_with = build_digest_email([], date_str="2026-12-09", fellowships=[fellow])
        msg_without = build_digest_email([], date_str="2026-12-09")

        assert "Daily Career" in str(msg_with["Subject"])
        assert "Daily Career" in str(msg_without["Subject"])
        parsed_with = BytesParser(policy=policy.default).parsebytes(msg_with.as_bytes())
        parsed_without = BytesParser(policy=policy.default).parsebytes(msg_without.as_bytes())
        html_with = parsed_with.get_body(preferencelist=("html",)).get_content()
        html_without = parsed_without.get_body(preferencelist=("html",)).get_content()
        assert "Mozilla Foundation Fellowship" in html_with
        assert "AI Fellowships &amp; Public-Interest Grants" in html_with
        assert "AI Fellowships &amp; Public-Interest Grants" not in html_without


class TestDailyDispatchV2Integration:
    """Verifies Wave 2 daily_dispatch wiring: drop_inactive, WAT date, fellowships, guard, control report."""

    def test_daily_dispatch_passes_drop_inactive_and_writes_control_report_and_admin_status(
        self, tmp_path, monkeypatch
    ):
        verify_calls: List[Dict[str, Any]] = []
        guard_calls: List[int] = []
        recorded_fellow_alerts: List[Any] = []

        orig_verify = daily_dispatch.verify_opportunities
        orig_guard = daily_dispatch.validate_pre_dispatch_artifacts

        def spy_verify(*args, **kwargs):
            verify_calls.append(dict(kwargs))
            return orig_verify(*args, **kwargs)

        def spy_guard(attachments, max_mb=10.0):
            guard_calls.append(len(attachments))
            return orig_guard(attachments, max_mb=max_mb)

        monkeypatch.setattr(daily_dispatch, "verify_opportunities", spy_verify)
        monkeypatch.setattr(daily_dispatch, "validate_pre_dispatch_artifacts", spy_guard)
        monkeypatch.setattr(
            daily_dispatch,
            "record_fellowship_alerts",
            lambda alerts, history_path: recorded_fellow_alerts.extend(alerts),
        )

        res = daily_dispatch.run_daily_job(
            dry_run=True,
            date_str="2026-12-09",
            output_dir=str(tmp_path),
            force=True,
        )

        assert res["status"] == "success"
        career = res["candidate_career"]

        # 1. verify_opportunities called with drop_inactive=True
        assert verify_calls, "Expected verify_opportunities to be called"
        assert verify_calls[0].get("drop_inactive") is True

        # 2. validate_pre_dispatch_artifacts called before send_email
        assert guard_calls, "Expected validate_pre_dispatch_artifacts to be called"
        assert career["pre_dispatch_guard"]["passed"] is True

        # 3. Fellowships discovered & at most 1 auto-attached inside 5-package cap
        assert career["fellowships"]["active_count"] >= 1
        assert career["fellowship_packages_count"] <= 1
        assert career["tailored_packages_count"] + career["fellowship_packages_count"] <= 5
        # Dry-run MUST NOT persist fellowship alerts
        assert recorded_fellow_alerts == []

        # 4. Unified control report and admin_status.json written
        assert Path(career["control_report_path"]).is_file()
        assert "daily_control_report_2026-12-09.md" in career["control_report_path"]
        assert Path(career["admin_status_path"]).is_file()
        admin_json = json.loads(Path(career["admin_status_path"]).read_text(encoding="utf-8"))
        assert admin_json["date"] == "2026-12-09"
        assert admin_json["dry_run"] is True
        assert admin_json["goal_summary"]["total"] == 8

        # 5. Exported .eml contains AI Fellowships top section
        eml_path = Path(career["dispatch_output"])
        assert eml_path.is_file()
        msg = BytesParser(policy=policy.default).parsebytes(eml_path.read_bytes())
        html_part = msg.get_body(preferencelist=("html",))
        assert html_part is not None
        assert "AI Fellowships" in html_part.get_content()

    def test_run_daily_job_uses_wat_date_when_date_str_is_none(self, tmp_path, monkeypatch):
        # Simulate 2026-12-09 23:30 UTC -> 2026-12-10 00:30 WAT!
        monkeypatch.setattr(
            daily_dispatch,
            "compute_wat_delivery_metrics",
            lambda: {
                "utc_timestamp": "2026-12-09T23:30:00+00:00",
                "wat_timestamp": "2026-12-10 00:30:00 WAT",
                "wat_date": "2026-12-10",
                "wat_hhmm": "00:30",
                "minutes_from_0800_wat": -450,
                "sla_met_by_0800_wat": True,
            },
        )
        captured: Dict[str, Any] = {}
        monkeypatch.setattr(
            daily_dispatch,
            "execute_combined_daily_run",
            lambda **kwargs: captured.update(kwargs) or {"status": "success", "candidate_career": {"opportunities_count": 0}},
        )

        res = daily_dispatch.run_daily_job(dry_run=True, date_str=None, output_dir=str(tmp_path), force=True)
        assert res["status"] == "success"
        assert captured["date_str"] == "2026-12-10"

    def test_live_run_records_fellowship_alerts_and_caps_total_packages_at_five(self, tmp_path, monkeypatch):
        recorded: List[Any] = []
        fellow = _sample_fellowship(days_remaining=6, milestone="7d")

        monkeypatch.setattr(daily_dispatch, "fetch_opportunities", lambda **kwargs: [])
        monkeypatch.setattr(daily_dispatch, "filter_opportunities", lambda *args, **kwargs: [])
        monkeypatch.setattr(daily_dispatch, "filter_new_opportunities", lambda *args, **kwargs: ([], 0))
        monkeypatch.setattr(daily_dispatch, "verify_opportunities", lambda *args, **kwargs: [])
        monkeypatch.setattr(
            daily_dispatch,
            "fetch_fellowships",
            lambda **kwargs: {"active": [fellow], "alerts": [fellow], "sources_telemetry": {}},
        )
        monkeypatch.setattr(
            daily_dispatch,
            "record_fellowship_alerts",
            lambda alerts, history_path: recorded.extend(alerts),
        )
        monkeypatch.setattr(daily_dispatch, "send_email", lambda *args, **kwargs: "sent-live")
        monkeypatch.setattr(daily_dispatch, "record_dispatched_opportunities", lambda *args, **kwargs: None)
        monkeypatch.setattr(daily_dispatch, "generate_daily_workflow_review", lambda **kwargs: {"report_path": ""})

        result = daily_dispatch.execute_candidate_career_workflow(
            profile=load_profile(allow_fallback=False),
            date_str="2026-12-09",
            dry_run=False,
            output_dir=tmp_path,
        )

        assert result["status"] == "success"
        assert result["fellowship_packages_count"] == 1
        assert len(recorded) == 1
        assert recorded[0].slug == fellow.slug
        assert Path(result["admin_status_path"]).is_file()


class TestV2CliSubcommands:
    """Verifies new V2 CLI commands: status, check, and fellowships."""

    def test_cli_status_human_and_json(self, tmp_path, capsys):
        rc_human = run_cli(["status", "--state-dir", str(tmp_path)])
        assert rc_human == 0
        out_human = capsys.readouterr().out
        assert "ADMINISTRATOR GOAL MATRIX" in out_human
        assert "G1" in out_human and "G8" in out_human

        rc_json = run_cli(["status", "--state-dir", str(tmp_path), "--json"])
        assert rc_json == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["goal_summary"]["total"] == 8
        assert len(payload["goals"]) == 8
        assert "ci_guard" in payload

    def test_cli_check_ci_and_runtime_pass_and_fail_exit_codes(self, tmp_path, capsys, monkeypatch):
        rc_ci = run_cli(["check", "--mode", "ci", "--json"])
        assert rc_ci == 0
        data_ci = json.loads(capsys.readouterr().out)
        assert data_ci["passed"] is True
        assert data_ci["mode"] == "ci"

        rc_rt = run_cli(["check", "--mode", "runtime", "--state-dir", str(tmp_path), "--json"])
        assert rc_rt == 0
        data_rt = json.loads(capsys.readouterr().out)
        assert data_rt["passed"] is True
        assert data_rt["mode"] == "runtime"

        import scheduler.control_loop as control_loop

        monkeypatch.setattr(
            control_loop,
            "run_ci_guard",
            lambda root: {
                "passed": False,
                "checks": [{"name": "mock_check", "passed": False, "detail": "forced failure"}],
                "failures": ["[mock_check] forced failure"],
            },
        )
        rc_fail = run_cli(["check", "--mode", "ci", "--json"])
        assert rc_fail == 1
        fail_payload = json.loads(capsys.readouterr().out)
        assert fail_payload["passed"] is False

    def test_cli_fellowships_list_and_tailor(self, tmp_path, capsys):
        rc_list = run_cli(["fellowships", "--json"])
        assert rc_list == 0
        listing = json.loads(capsys.readouterr().out)
        assert listing["active_count"] >= 2
        slugs = [item["slug"] for item in listing["active"]]
        assert any("mozilla" in s for s in slugs)
        assert any("openai" in s for s in slugs)

        out_dir = tmp_path / "mozilla_pkt"
        rc_tailor = run_cli([
            "fellowships",
            "--tailor", "mozilla",
            "--output-dir", str(out_dir),
            "--json",
        ])
        assert rc_tailor == 0
        pkt = json.loads(capsys.readouterr().out)
        assert pkt["fact_judge_passed"] is True
        assert Path(pkt["files"]["cv_pdf"]).read_bytes().startswith(b"%PDF")
        assert Path(pkt["files"]["sop_pdf"]).read_bytes().startswith(b"%PDF")
        assert Path(pkt["files"]["cv_docx"]).read_bytes().startswith(b"PK")
        assert Path(pkt["files"]["portal_guide_md"]).is_file()

        rc_bad = run_cli(["fellowships", "--tailor", "nonexistent_fellowship_slug_xyz"])
        assert rc_bad == 1


class TestWorkflowCloudflareAndCleanupArtifacts:
    """Static verification of workflow YAML, Cloudflare Workers cron, runbook, script, and cleanup."""

    def test_daily_dispatch_workflow_v2_hardening(self):
        wf = (PROJECT_ROOT / ".github" / "workflows" / "daily_dispatch.yml").read_text(encoding="utf-8")
        # Bandit mode enabled: no 'sequential' default fallback
        assert "vars.ATS_ROTATION_MODE || 'sequential'" not in wf
        assert "vars.ATS_ROTATION_MODE || ''" in wf
        # Cron fallback preserved
        assert "0 7 * * *" in wf
        assert "15 7 * * *" in wf
        # Durable orphan state branch + permissions + cache fallback
        assert "contents: write" in wf
        assert "models: read" in wf
        assert "checkout --orphan state" in wf
        assert "actions/cache@v4" in wf
        # CI guard & control report summary
        assert "python cli/main.py check --mode ci" in wf
        assert "daily_control_report_" in wf
        assert "GITHUB_STEP_SUMMARY" in wf

    def test_cloudflare_cron_bundle_complete_and_secret_free(self):
        cf_dir = PROJECT_ROOT / "infra" / "cloudflare-cron"
        wrangler = (cf_dir / "wrangler.toml").read_text(encoding="utf-8")
        worker = (cf_dir / "src" / "index.js").read_text(encoding="utf-8")
        readme = (cf_dir / "README.md").read_text(encoding="utf-8")

        assert '"48 6 * * *"' in wrangler
        assert '"55 6 * * *"' in wrangler
        assert "ghp_" not in wrangler and "github_pat_" not in wrangler

        assert "daily_dispatch.yml" in worker
        assert "/dispatches" in worker
        assert "GITHUB_PAT" in worker
        assert "attempt <= 2" in worker

        assert "wrangler secret put GITHUB_PAT" in readme
        assert "cron-job.org" in readme
        assert "Rotation" in readme or "rotation" in readme

    def test_cleanup_runbook_powershell_script_and_local_cleanup(self):
        runbook = (PROJECT_ROOT / "docs" / "PLATFORM_CLEANUP_RUNBOOK.md").read_text(encoding="utf-8")
        assert "HardwareEngine.gs" in runbook
        assert "Code.gs" in runbook
        assert "Nice-Major/Nice-Major" in runbook

        ps1 = (PROJECT_ROOT / "scripts" / "schedule_task.ps1").read_text(encoding="utf-8")
        assert "teamwork_projects" not in ps1
        assert "[switch]$Live" in ps1
        assert "Register-ScheduledTask" in ps1

        # Stale local dirs removed; preserved submission packets kept
        assert not (PROJECT_ROOT / "output" / "tailored").exists()
        assert not (PROJECT_ROOT / "output" / "gates_foundation").exists()
        assert not (PROJECT_ROOT / "output" / "gates_foundation_live_test").exists()
        assert (PROJECT_ROOT / "output" / "applications" / "Gates_Foundation_AI_Fellow_Africa_Regional_Offices").is_dir()
        assert (PROJECT_ROOT / "output" / "applications" / "Mozilla_Foundation_Fellowship_2027").is_dir()
        assert (PROJECT_ROOT / "output" / "applications" / "OpenAI_Foundation_Fellowship_2027").is_dir()

        # Goal contract updated cleanly
        contract = load_goal_contract(PROJECT_ROOT / "config" / "goal_contract.json")
        assert len(contract["goals"]) == 8
        assert all(g["status"] == "implemented" for g in contract["goals"])
