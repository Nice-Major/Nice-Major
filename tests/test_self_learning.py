"""
Hermetic tests for the Daily Self-Learning & Continuous Improvement Engine (MAPE-K).
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from cli.main import run_cli
from scheduler.self_learning import (
    compute_wat_delivery_metrics,
    evaluate_goal_alignment,
    get_adaptive_discovery_plan,
    load_learning_state,
    record_daily_run_and_learn,
)
from tailoring.llm_tailor import (
    draft_llm_cover_letter_paragraphs,
    get_llm_tailor_telemetry,
    reset_llm_tailor_telemetry,
)
from ingestion.parser import load_profile


def _sample_ats_telemetry(
    ashby_elig: int = 18,
    gh_elig: int = 16,
    personio_elig: int = 5,
    lever_elig: int = 1,
    sr_elig: int = 0,
    workable_elig: int = 0,
    workable_rl: int = 0,
):
    return {
        "greenhouse": {"scanned": 40, "live_200": 22, "title_matched": 300, "eligible": gh_elig, "rate_limited": 0, "elapsed_sec": 30.0, "stopped_reason": "completed"},
        "lever": {"scanned": 34, "live_200": 10, "title_matched": 16, "eligible": lever_elig, "rate_limited": 0, "elapsed_sec": 90.0, "stopped_reason": "wall_clock_cap"},
        "ashby": {"scanned": 40, "live_200": 36, "title_matched": 180, "eligible": ashby_elig, "rate_limited": 0, "elapsed_sec": 26.0, "stopped_reason": "completed"},
        "smartrecruiters": {"scanned": 40, "live_200": 38, "title_matched": 18, "eligible": sr_elig, "rate_limited": 0, "elapsed_sec": 25.0, "stopped_reason": "completed"},
        "workable": {"scanned": 40, "live_200": 12, "title_matched": 30, "eligible": workable_elig, "rate_limited": workable_rl, "elapsed_sec": 30.0, "stopped_reason": "completed"},
        "personio": {"scanned": 40, "live_200": 24, "title_matched": 110, "eligible": personio_elig, "rate_limited": 0, "elapsed_sec": 22.0, "stopped_reason": "completed"},
    }


class TestAdaptiveBanditAndModeSwitching:
    def test_bandit_boosts_high_yield_providers_and_preserves_floor(self):
        state = {
            "runs": [
                {"eligible_count": 40, "ats_telemetry": _sample_ats_telemetry()},
                {"eligible_count": 38, "ats_telemetry": _sample_ats_telemetry()},
            ]
        }
        plan = get_adaptive_discovery_plan(state, default_boards=40, default_mode="sequential")
        budgets = plan["boards_by_provider"]

        # High-yield Ashby & Greenhouse must receive substantially more boards than zero-yield Workable/SmartRecruiters
        assert budgets["ashby"] > budgets["workable"]
        assert budgets["greenhouse"] > budgets["smartrecruiters"]
        assert budgets["ashby"] >= 50
        assert budgets["greenhouse"] >= 50
        # Exploration floor respected (never zeroed out)
        for cnt in budgets.values():
            assert 12 <= cnt <= 80
        # Total budget conserved around 240
        assert sum(budgets.values()) == 240
        assert plan["rotation_mode"] == "sequential"

    def test_rate_limit_safety_valve_clamps_offending_provider(self):
        state = {
            "runs": [
                {"eligible_count": 40, "ats_telemetry": _sample_ats_telemetry(workable_elig=20, workable_rl=3)},
            ]
        }
        plan = get_adaptive_discovery_plan(state, default_boards=40)
        assert plan["boards_by_provider"]["workable"] == 12
        assert any("Rate-limit safety valve" in r for r in plan["reasons"])

    def test_consecutive_low_yield_switches_to_random_exploration(self):
        state = {
            "runs": [
                {"eligible_count": 2, "ats_telemetry": _sample_ats_telemetry(ashby_elig=1, gh_elig=1, personio_elig=0, lever_elig=0)},
                {"eligible_count": 3, "ats_telemetry": _sample_ats_telemetry(ashby_elig=2, gh_elig=1, personio_elig=0, lever_elig=0)},
            ]
        }
        plan = get_adaptive_discovery_plan(state, default_boards=40, default_mode="sequential")
        assert plan["rotation_mode"] == "random"
        assert any("random" in r.lower() for r in plan["reasons"])


class TestGoalScorecardAndDeliverySLA:
    def test_wat_sla_early_vs_late_scoring(self):
        early_utc = datetime.datetime(2026, 12, 3, 6, 48, 0, tzinfo=datetime.timezone.utc)  # 07:48 WAT
        late_utc = datetime.datetime(2026, 12, 3, 8, 15, 0, tzinfo=datetime.timezone.utc)   # 09:15 WAT

        early_m = compute_wat_delivery_metrics(now_utc=early_utc)
        late_m = compute_wat_delivery_metrics(now_utc=late_utc)
        assert early_m["sla_met_by_0800_wat"] is True
        assert early_m["minutes_from_0800_wat"] == -12
        assert late_m["sla_met_by_0800_wat"] is False
        assert late_m["minutes_from_0800_wat"] == 75

        on_time_card = evaluate_goal_alignment({
            "dry_run": False,
            "eligible_count": 25,
            "emailed_count": 5,
            "unique_companies_emailed": 5,
            "scored_count": 10,
            "top_score": 96.0,
            "score_spread": 14.0,
            "tailored_count": 5,
            "avg_cover_letter_words": 310.0,
            "llm_telemetry": {"llm_succeeded": 5, "fact_judge_rejections": 0},
            "delivery": early_m,
        })
        assert on_time_card["overall_score"] == 100.0
        assert on_time_card["grade"] == "A"

        late_card = evaluate_goal_alignment({
            "dry_run": False,
            "eligible_count": 25,
            "emailed_count": 5,
            "unique_companies_emailed": 5,
            "scored_count": 10,
            "top_score": 98.5,
            "score_spread": 1.6,  # compressed!
            "tailored_count": 5,
            "avg_cover_letter_words": 310.0,
            "llm_telemetry": {"llm_succeeded": 0, "fact_judge_rejections": 0, "last_error_reason": "no token"},
            "delivery": late_m,
        })
        assert late_card["goals"]["g4_delivery_sla_0800_wat"]["score"] == 0.0
        assert any("Score compression" in g for g in late_card["gaps"])
        assert any("08:00 AM WAT" in g for g in late_card["gaps"])


class TestPersistenceMultiDayGapsAndCLI:
    def test_multi_day_learning_persists_state_reports_and_cli_learn(self, tmp_path, capsys):
        state_path = tmp_path / "state" / "learning_state.json"

        for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
            res = record_daily_run_and_learn(
                state_path=state_path,
                run_snapshot={
                    "date": day,
                    "dry_run": False,
                    "eligible_count": 20,
                    "emailed_count": 5,
                    "unique_companies_emailed": 5,
                    "scored_count": 10,
                    "top_score": 95.0,
                    "score_spread": 11.0,
                    "tailored_count": 5,
                    "avg_cover_letter_words": 300.0,
                    "missing_skills_today": ["Google Cloud Platform (GCP)", f"OneOff-{day}"],
                    "ats_telemetry": _sample_ats_telemetry(),
                    "llm_telemetry": {"llm_succeeded": 5, "fact_judge_rejections": 0},
                },
                output_dir=tmp_path,
                now_utc=datetime.datetime(2026, 12, 3, 6, 50, 0, tzinfo=datetime.timezone.utc),
            )
            assert Path(res["report_path"]).is_file()

        state = load_learning_state(state_path)
        assert len(state["runs"]) == 3
        assert len(state["skill_gap_days"]["Google Cloud Platform (GCP)"]) == 3
        assert len(state["skill_gap_days"]["OneOff-2026-12-01"]) == 1
        assert "HIGH CONFIDENCE (>=3 days)" in res["report_markdown"]
        assert "OneOff-2026-12-01" not in res["report_markdown"]

        # Verify CLI `learn --json`
        rc = run_cli(["learn", "--state-file", str(state_path), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["runs_tracked"] == 3
        assert payload["adaptive_policy"]["boards_by_provider"]["ashby"] > payload["adaptive_policy"]["boards_by_provider"]["workable"]

    def test_llm_tailor_telemetry_tracks_success_and_retries(self):
        profile = load_profile(Path("data/profile-data.json"))
        reset_llm_tailor_telemetry()

        attempts = []

        def retry_then_pass(endpoint, messages, **kwargs):
            attempts.append(1)
            if len(attempts) == 1:
                return json.dumps({"paragraphs": ["I have 99 years of experience and boosted speed by 888%.", "Short second paragraph."]})
            return json.dumps({
                "paragraphs": [
                    "I am applying for the Cloud Engineer role at Nimbus using my AWS and Azure production experience.",
                    "At TeKnowledge, I sustained 99.9% uptime and resolved 99% of L3 incidents on the first day.",
                    "I look forward to contributing to Nimbus.",
                ]
            })

        out = draft_llm_cover_letter_paragraphs(
            profile,
            job_text="Cloud Engineer role requiring AWS, Azure, Kubernetes.",
            target_role="Cloud Engineer",
            company_name="Nimbus",
            caller=retry_then_pass,
        )
        assert out is not None
        tel = get_llm_tailor_telemetry()
        assert tel["calls"] == 1
        assert tel["fact_judge_retries"] == 1
        assert tel["llm_succeeded"] == 1
        assert tel["fact_judge_rejections"] == 0
