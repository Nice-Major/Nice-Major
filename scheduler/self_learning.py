"""
Daily Self-Learning & Continuous Self-Improvement Engine (MAPE-K Loop).
Module: scheduler.self_learning

Implements a guardrailed, auditable closed-loop learning pattern persisted in
`output/state/learning_state.json` across daily runs:
  1. MONITOR: Records rolling 60-day run telemetry (WAT delivery SLA, per-ATS yield,
     score spread, LLM tailoring & Fact Judge health, recurring skill gaps).
  2. ANALYZE: Grades every run 0-100 against the candidate's 4 explicit goals
     (Discovery/Eligibility, Ranking Differentiation, Tailoring Quality, 08:00 WAT SLA).
  3. PLAN: Computes bounded adaptive parameters for tomorrow's run using a
     UCB1/yield-weighted Multi-Armed Bandit allocator across the 6 ATS providers,
     rate-limit safety valves, and dry-spell exploration mode switching.
  4. EXECUTE: Persists `adaptive_policy` consumed automatically by the next run's
     discovery engine—never modifying verified candidate profile facts (SSOT).
"""

from __future__ import annotations

import datetime
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from discovery.board_registry import SUPPORTED_ATS_PROVIDERS

LEARNING_SCHEMA_VERSION = 1
MAX_RUN_HISTORY = 60
WAT_OFFSET = datetime.timezone(datetime.timedelta(hours=1))
DEFAULT_LEARNING_STATE_PATH = Path("output/state/learning_state.json")


def _empty_state() -> Dict[str, Any]:
    return {
        "schema_version": LEARNING_SCHEMA_VERSION,
        "updated_at": "",
        "live_runs": [],
        "dry_runs": [],
        "runs": [],
        "provider_stats": {},
        "skill_gap_days": {},
        "adaptive_policy": {
            "boards_by_provider": {},
            "rotation_mode": "sequential",
            "reasons": [],
            "updated_at": "",
        },
        "decision_log": [],
    }


def load_learning_state(path: Path = DEFAULT_LEARNING_STATE_PATH) -> Dict[str, Any]:
    """Loads persisted multi-day learning state, returning a clean default if absent/corrupt."""
    p = Path(path)
    if not p.is_file():
        return _empty_state()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_state()
    if not isinstance(data, dict) or data.get("schema_version") != LEARNING_SCHEMA_VERSION:
        return _empty_state()
    base = _empty_state()
    base.update(data)

    # Migrate and normalize live_runs vs dry_runs while keeping `runs` synced to `live_runs`
    raw_runs = data.get("runs") if isinstance(data.get("runs"), list) else []
    if isinstance(data.get("live_runs"), list):
        live_runs = [r for r in data["live_runs"] if isinstance(r, dict) and not r.get("dry_run")]
        legacy_dry: List[Dict[str, Any]] = []
    else:
        live_runs = [r for r in raw_runs if isinstance(r, dict) and not r.get("dry_run")]
        legacy_dry = [r for r in raw_runs if isinstance(r, dict) and r.get("dry_run")]

    if isinstance(data.get("dry_runs"), list):
        dry_runs = [r for r in data["dry_runs"] if isinstance(r, dict)]
    else:
        dry_runs = legacy_dry

    base["live_runs"] = live_runs
    base["dry_runs"] = dry_runs
    base["runs"] = list(live_runs)
    if not isinstance(base.get("provider_stats"), dict):
        base["provider_stats"] = {}
    if not isinstance(base.get("skill_gap_days"), dict):
        base["skill_gap_days"] = {}
    if not isinstance(base.get("adaptive_policy"), dict):
        base["adaptive_policy"] = _empty_state()["adaptive_policy"]
    if not isinstance(base.get("decision_log"), list):
        base["decision_log"] = []
    return base


def save_learning_state(state: Dict[str, Any], path: Path = DEFAULT_LEARNING_STATE_PATH) -> None:
    """Atomically persists learning state to disk."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def compute_wat_delivery_metrics(
    now_utc: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """
    Computes current WAT (UTC+1) timestamp and minutes delta vs. the 08:00 AM WAT SLA.
    Negative minutes_from_0800_wat means delivered early; positive means late.
    """
    utc_dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=datetime.timezone.utc)
    wat_dt = utc_dt.astimezone(WAT_OFFSET)
    target_0800 = wat_dt.replace(hour=8, minute=0, second=0, microsecond=0)
    delta_minutes = int(round((wat_dt - target_0800).total_seconds() / 60.0))
    return {
        "utc_timestamp": utc_dt.isoformat(),
        "wat_timestamp": wat_dt.strftime("%Y-%m-%d %H:%M:%S WAT"),
        "wat_date": wat_dt.date().isoformat(),
        "wat_hhmm": wat_dt.strftime("%H:%M"),
        "minutes_from_0800_wat": delta_minutes,
        "sla_met_by_0800_wat": delta_minutes <= 0,
    }


def _aggregate_provider_stats(
    runs: Sequence[Dict[str, Any]],
    window: int = 14,
) -> Dict[str, Dict[str, Any]]:
    """Computes rolling per-ATS provider yield, latency, and rate-limit statistics."""
    recent = list(runs)[-window:]
    stats: Dict[str, Dict[str, Any]] = {}
    for prov in SUPPORTED_ATS_PROVIDERS:
        total_scanned = 0
        total_live = 0
        total_matched = 0
        total_eligible = 0
        total_rate_limited = 0
        recent_rate_limited = 0
        total_elapsed = 0.0
        runs_seen = 0
        wall_caps = 0

        for idx, run in enumerate(recent):
            tel = (run.get("ats_telemetry") or {}).get(prov)
            if not isinstance(tel, dict):
                continue
            runs_seen += 1
            scanned = int(tel.get("scanned", 0) or 0)
            total_scanned += scanned
            total_live += int(tel.get("live_200", 0) or 0)
            total_matched += int(tel.get("title_matched", 0) or 0)
            total_eligible += int(tel.get("eligible", 0) or 0)
            rl = int(tel.get("rate_limited", 0) or 0)
            total_rate_limited += rl
            if idx >= max(0, len(recent) - 3):
                recent_rate_limited += rl
            total_elapsed += float(tel.get("elapsed_sec", 0.0) or 0.0)
            if str(tel.get("stopped_reason", "")) == "wall_clock_cap":
                wall_caps += 1

        eligible_per_board = (total_eligible / total_scanned) if total_scanned > 0 else 0.0
        eligible_per_min = (total_eligible / (total_elapsed / 60.0)) if total_elapsed > 1.0 else 0.0
        live_rate = (total_live / total_scanned) if total_scanned > 0 else 0.0

        stats[prov] = {
            "runs_seen": runs_seen,
            "total_scanned": total_scanned,
            "total_live": total_live,
            "total_matched": total_matched,
            "total_eligible": total_eligible,
            "total_rate_limited": total_rate_limited,
            "recent_rate_limited": recent_rate_limited,
            "wall_clock_caps": wall_caps,
            "avg_elapsed_sec": round(total_elapsed / runs_seen, 2) if runs_seen else 0.0,
            "live_rate": round(live_rate, 3),
            "eligible_per_board": round(eligible_per_board, 4),
            "eligible_per_min": round(eligible_per_min, 2),
        }
    return stats


def get_adaptive_discovery_plan(
    state: Dict[str, Any],
    providers: Sequence[str] = SUPPORTED_ATS_PROVIDERS,
    default_boards: int = 40,
    default_mode: str = "sequential",
) -> Dict[str, Any]:
    """
    Computes bounded, yield-adaptive board budgets across ATS providers using a
    UCB1 Multi-Armed Bandit allocator + rate-limit safety valve + dry-spell mode toggle.
    """
    active_providers = [p for p in providers if p in SUPPORTED_ATS_PROVIDERS]
    if not active_providers:
        return {"boards_by_provider": {}, "rotation_mode": default_mode, "reasons": []}

    raw_runs = state.get("live_runs") if isinstance(state.get("live_runs"), list) else (state.get("runs") or [])
    runs = [r for r in raw_runs if isinstance(r, dict) and not r.get("dry_run")]
    ats_runs = [r for r in runs if isinstance(r.get("ats_telemetry"), dict) and r.get("ats_telemetry")]
    reasons: List[str] = []

    # Cold-start: uniform allocation until we have at least 1 real ATS telemetry observation
    if not ats_runs:
        return {
            "boards_by_provider": {p: default_boards for p in active_providers},
            "rotation_mode": default_mode,
            "reasons": ["Cold-start: using uniform ATS board budget until telemetry accumulates."],
        }

    pstats = _aggregate_provider_stats(ats_runs, window=14)
    total_budget = len(active_providers) * int(default_boards)
    min_boards = max(10, int(round(default_boards * 0.30)))
    max_boards = min(100, int(round(default_boards * 2.0)))

    total_scans_all = sum(pstats.get(p, {}).get("total_scanned", 0) for p in active_providers)
    log_n = math.log(max(2, total_scans_all + 1))

    # Compute bounded UCB1 score combining empirical eligible yield + exploration bonus
    raw_weights: Dict[str, float] = {}
    rate_limited_provs: List[str] = []
    for p in active_providers:
        st = pstats.get(p, {})
        scanned = int(st.get("total_scanned", 0))
        yield_board = float(st.get("eligible_per_board", 0.0))
        yield_min = float(st.get("eligible_per_min", 0.0))
        recent_rl = int(st.get("recent_rate_limited", 0))
        wall_caps = int(st.get("wall_clock_caps", 0))

        # Rate-limit safety valve overrides aggressive scanning
        if recent_rl > 0:
            rate_limited_provs.append(p)
            raw_weights[p] = 0.0
            continue

        # Exploration bonus prevents zero-yield providers from starving permanently
        exploration = 0.12 * math.sqrt(log_n / max(1, scanned))
        # Efficiency factor: reward providers producing eligible roles quickly; gently damp wall-cap hits
        speed_bonus = min(0.25, yield_min / 120.0)
        wall_penalty = 0.65 if wall_caps > 0 and yield_board < 0.08 else 1.0
        raw_weights[p] = max(0.02, (yield_board + speed_bonus + exploration) * wall_penalty)

    # First assign floors to every provider, then allocate remaining budget proportionally
    allocated: Dict[str, int] = {p: min_boards for p in active_providers}
    remaining = max(0, total_budget - sum(allocated.values()))

    eligible_for_extra = [p for p in active_providers if p not in rate_limited_provs]
    weight_sum = sum(raw_weights.get(p, 0.0) for p in eligible_for_extra)

    if remaining > 0 and weight_sum > 0:
        for p in eligible_for_extra:
            share = int(round(remaining * (raw_weights[p] / weight_sum)))
            allocated[p] = min(max_boards, allocated[p] + share)

        # Normalize rounding drift to stay close to total_budget without violating [min_boards, max_boards]
        drift = total_budget - sum(allocated.values())
        ranked_provs = sorted(eligible_for_extra, key=lambda x: raw_weights[x], reverse=(drift > 0))
        idx = 0
        guard = 0
        while drift != 0 and ranked_provs and guard < 200:
            guard += 1
            cand = ranked_provs[idx % len(ranked_provs)]
            if drift > 0 and allocated[cand] < max_boards:
                allocated[cand] += 1
                drift -= 1
            elif drift < 0 and allocated[cand] > min_boards:
                allocated[cand] -= 1
                drift += 1
            idx += 1

    # Summarize human-readable allocation rationale
    boosted = [f"{p}->{allocated[p]}" for p in active_providers if allocated[p] > default_boards + 4]
    trimmed = [f"{p}->{allocated[p]}" for p in active_providers if allocated[p] < default_boards - 4]
    if boosted:
        reasons.append(f"Bandit boosted high-yield ATS budgets: {', '.join(boosted)}.")
    if trimmed:
        reasons.append(f"Bandit shifted slow/low-yield ATS to exploration floor: {', '.join(trimmed)}.")
    if rate_limited_provs:
        reasons.append(
            f"Rate-limit safety valve clamped {', '.join(rate_limited_provs)} to {min_boards} boards."
        )

    # Dry-spell exploration mode switch: if last 2 live runs found < 5 new eligible opps, jump via random mode
    rotation_mode = default_mode
    recent_two = ats_runs[-2:]
    if (
        default_mode == "sequential"
        and len(recent_two) >= 2
        and all(int(r.get("eligible_count", 0) or 0) < 5 for r in recent_two)
    ):
        rotation_mode = "random"
        reasons.append(
            "Auto-switched next run to 'random' rotation after 2 consecutive low-yield (<5 eligible) sequential runs."
        )

    return {
        "boards_by_provider": allocated,
        "rotation_mode": rotation_mode,
        "reasons": reasons or ["Balanced ATS board budgets maintained from rolling telemetry."],
    }


def evaluate_goal_alignment(
    run_snapshot: Dict[str, Any],
    prior_runs: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    """
    Scores a daily pipeline execution (0-100) directly against the user's 4 explicit goals:
      G1: Cross-board Nigeria-remote / visa-eligible discovery (25 pts)
      G2: Filtering & ranking precision / score differentiation (25 pts)
      G3: Curated tailored document quality & zero-hallucination grounding (25 pts)
      G4: On-time delivery by 08:00 AM WAT (25 pts)
    """
    gaps: List[str] = []
    auto_actions: List[str] = []

    # --- G1: Discovery & Geo-Eligibility (25 pts) ---
    eligible = int(run_snapshot.get("eligible_count", 0) or 0)
    emailed = int(run_snapshot.get("emailed_count", 0) or 0)
    unique_companies = int(run_snapshot.get("unique_companies_emailed", emailed) or 0)
    g1_coverage = min(15.0, (eligible / 15.0) * 15.0)
    g1_diversity = min(10.0, (unique_companies / 5.0) * 10.0)
    g1_score = round(g1_coverage + g1_diversity, 1)
    if eligible < 5:
        gaps.append(f"Low Nigeria-remote/visa eligible discovery yield ({eligible} eligible).")
        auto_actions.append("Bandit reallocates scan budget to higher-yield ATS boards and enables random exploration if dry spell persists.")

    # --- G2: Filtering & Ranking Differentiation (25 pts) ---
    scored = int(run_snapshot.get("scored_count", 0) or 0)
    top_score = float(run_snapshot.get("top_score", 0.0) or 0.0)
    score_spread = float(run_snapshot.get("score_spread", 0.0) or 0.0)
    g2_fit = min(15.0, (top_score / 90.0) * 15.0) if scored > 0 else 0.0
    if scored >= 5 and score_spread < 4.0:
        # Score compression detected (e.g., all roles clustered at 97-98.5%)
        g2_diff = 4.0
        gaps.append(
            f"Score compression detected: {scored} scored roles clustered within a {score_spread:.1f}-point band "
            f"(tie-breaker precision is doing the ranking work)."
        )
        auto_actions.append("Multi-signal tie-breaker (matched skill count, direct Nigeria-remote priority, fewer missing skills) applied.")
    elif scored >= 5 and score_spread < 12.0:
        g2_diff = 7.5
    elif scored >= 2:
        g2_diff = 10.0
    else:
        g2_diff = 4.0 if scored == 1 else 0.0
    g2_score = round(g2_fit + g2_diff, 1)

    # --- G3: Curated Tailoring Quality & Grounding (25 pts) ---
    # Deterministic-only tailoring is capped at 20/25; 25/25 requires verified LLM synthesis (llm_succeeded > 0).
    tailored_count = int(run_snapshot.get("tailored_count", 0) or 0)
    llm_tel = run_snapshot.get("llm_telemetry") or {}
    llm_succeeded = int(llm_tel.get("llm_succeeded", 0) or 0)
    fact_rejects = int(llm_tel.get("fact_judge_rejections", 0) or 0)
    avg_words = float(run_snapshot.get("avg_cover_letter_words", 0.0) or 0.0)
    g3_packages = min(12.0, (tailored_count / 3.0) * 12.0)
    g3_grounding = 8.0 if fact_rejects == 0 else max(2.0, 8.0 - 2.0 * fact_rejects)
    if llm_succeeded > 0:
        g3_prose = 5.0
        g3_score = round(min(25.0, g3_packages + g3_grounding + g3_prose), 1)
    else:
        raw_g3 = g3_packages + g3_grounding
        if tailored_count > 0 and avg_words > 0 and not (180 <= avg_words <= 460):
            raw_g3 = max(0.0, raw_g3 - 2.0)
        g3_score = round(min(20.0, raw_g3), 1)
    if tailored_count == 0 and emailed > 0:
        gaps.append("Opportunities were emailed without tailored PDF/DOCX packages (all scored below tailoring threshold).")
    if tailored_count > 0 and llm_succeeded == 0:
        provider_reason = llm_tel.get("last_error_reason") or "no LLM token configured in this environment"
        gaps.append(f"LLM Writer Agent did not run ({provider_reason}); deterministic JD-grounded engine was used.")
        auto_actions.append("GitHub Actions automatically activates free GitHub Models via GITHUB_TOKEN (models: read); add GEMINI_API_KEY locally if desired.")
    if fact_rejects > 0:
        gaps.append(f"Fact Judge intercepted {fact_rejects} ungrounded LLM draft(s) and safely protected SSOT integrity.")

    # --- G4: On-Time Delivery SLA (By 08:00 AM WAT) (25 pts) ---
    delivery = run_snapshot.get("delivery") or {}
    mins_delta = int(delivery.get("minutes_from_0800_wat", 0) or 0)
    is_dry = bool(run_snapshot.get("dry_run", False))
    if is_dry:
        g4_score = 25.0
        g4_status = "dry_run"
    elif mins_delta <= 0:
        g4_score = 25.0
        g4_status = f"on_time ({abs(mins_delta)}m early)"
    elif mins_delta <= 15:
        g4_score = 18.0
        g4_status = f"slightly_late (+{mins_delta}m)"
        gaps.append(f"Delivery missed 08:00 AM WAT SLA by +{mins_delta} minutes.")
    elif mins_delta <= 60:
        g4_score = 10.0
        g4_status = f"late (+{mins_delta}m)"
        gaps.append(f"Delivery arrived +{mins_delta} minutes after 08:00 AM WAT (GitHub Actions schedule queue delay).")
    else:
        g4_score = 0.0
        g4_status = f"severely_late (+{mins_delta}m)"
        gaps.append(
            f"Delivery arrived +{mins_delta} minutes after 08:00 AM WAT ({delivery.get('wat_timestamp', 'unknown')}). "
            f"GitHub Actions cron experienced heavy delay; use an exact-time external webhook (cron-job.org -> workflow_dispatch at 07:48 WAT) or Windows Task Scheduler."
        )

    overall = round(min(100.0, g1_score + g2_score + g3_score + g4_score), 1)
    if overall >= 90.0:
        grade = "A"
    elif overall >= 80.0:
        grade = "B"
    elif overall >= 70.0:
        grade = "C"
    elif overall >= 55.0:
        grade = "D"
    else:
        grade = "F"

    # Compute 7-day trend vs prior live runs only (never dry runs)
    live_prior = [r for r in list(prior_runs) if isinstance(r, dict) and not r.get("dry_run")]
    recent_scores = [
        float((r.get("goal_scorecard") or {}).get("overall_score", 0.0))
        for r in live_prior[-7:]
        if isinstance(r.get("goal_scorecard"), dict)
    ]
    prior_avg = round(sum(recent_scores) / len(recent_scores), 1) if recent_scores else None
    trend_delta = round(overall - prior_avg, 1) if prior_avg is not None else 0.0

    return {
        "overall_score": overall,
        "grade": grade,
        "is_dry_run": is_dry,
        "prior_7d_avg": prior_avg,
        "trend_delta": trend_delta,
        "goals": {
            "g1_discovery_eligibility": {"score": g1_score, "max": 25.0, "eligible": eligible, "unique_companies": unique_companies},
            "g2_filtering_ranking": {"score": g2_score, "max": 25.0, "top_score": top_score, "score_spread": score_spread},
            "g3_tailoring_quality": {"score": g3_score, "max": 25.0, "tailored": tailored_count, "llm_succeeded": llm_succeeded, "fact_rejects": fact_rejects},
            "g4_delivery_sla_0800_wat": {"score": g4_score, "max": 25.0, "status": g4_status, "minutes_from_0800_wat": mins_delta},
        },
        "gaps": gaps,
        "auto_actions": auto_actions,
    }


def render_self_learning_markdown(
    state: Dict[str, Any],
    scorecard: Dict[str, Any],
    next_plan: Dict[str, Any],
    latest_run: Dict[str, Any],
) -> str:
    """Renders a concise, high-signal Self-Learning & Goal-vs-Actual Report in Markdown."""
    date_str = str(latest_run.get("date") or datetime.date.today().isoformat())
    goals = scorecard.get("goals") or {}
    g1 = goals.get("g1_discovery_eligibility") or {}
    g2 = goals.get("g2_filtering_ranking") or {}
    g3 = goals.get("g3_tailoring_quality") or {}
    g4 = goals.get("g4_delivery_sla_0800_wat") or {}
    trend_str = (
        f" (vs. 7-day avg {scorecard['prior_7d_avg']}%: {scorecard['trend_delta']:+.1f})"
        if scorecard.get("prior_7d_avg") is not None
        else " (baseline run)"
    )

    is_dry = bool(latest_run.get("dry_run", False))
    mode_prefix = "[DRY-RUN] " if is_dry else ""
    live_count = len(state.get("live_runs", state.get("runs", [])))
    dry_count = len(state.get("dry_runs", []))

    lines = [
        f"# {mode_prefix}Self-Learning & Goal-Alignment Report ({date_str})",
        "",
        f"**Overall Goal Alignment:** **{scorecard['overall_score']}/100 (Grade {scorecard['grade']})**{trend_str}  ",
        f"**Run Window:** {live_count} live run(s) tracked ({dry_count} dry-run(s) isolated) | "
        f"**Delivery Time:** `{(latest_run.get('delivery') or {}).get('wat_timestamp', 'N/A')}`",
        "",
        "## 1. Goal-vs-Actual Scorecard",
        "| Goal | Score | Actual Signal |",
        "|---|---:|---|",
        f"| G1: Discovery & Nigeria-Remote/Visa Eligibility | {g1.get('score', 0)}/25 | {g1.get('eligible', 0)} eligible across {g1.get('unique_companies', 0)} emailed employers |",
        f"| G2: Filtering & Ranking Precision | {g2.get('score', 0)}/25 | Top fit {g2.get('top_score', 0):.1f}%, score spread {g2.get('score_spread', 0):.1f} pts |",
        f"| G3: Tailoring Quality & SSOT Grounding | {g3.get('score', 0)}/25 | {g3.get('tailored', 0)} packages, {g3.get('llm_succeeded', 0)} LLM-written, {g3.get('fact_rejects', 0)} Fact-Judge blocks |",
        f"| G4: On-Time Delivery (By 08:00 AM WAT) | {g4.get('score', 0)}/25 | {g4.get('status', 'unknown')} |",
        "",
        "## 2. Autonomous Self-Improvements Applied for Next Run",
        f"- **Next ATS Rotation Mode:** `{next_plan.get('rotation_mode', 'sequential')}`",
        "- **Adaptive ATS Board Budgets (UCB1 Bandit):** "
        + ", ".join(f"`{p}={cnt}`" for p, cnt in (next_plan.get("boards_by_provider") or {}).items()),
    ]
    for reason in next_plan.get("reasons") or []:
        lines.append(f"- {reason}")

    pstats = state.get("provider_stats") or {}
    if pstats:
        lines.extend([
            "",
            "## 3. Rolling 14-Day ATS Provider Yield Leaderboard",
            "| Provider | Runs | Scanned | Live Rate | Eligible | Eligible/Board | Eligible/Min | Rate-Limits | Next Budget |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        next_budgets = next_plan.get("boards_by_provider") or {}
        ordered_provs = sorted(
            pstats.items(),
            key=lambda kv: (kv[1].get("eligible_per_board", 0.0), kv[1].get("total_eligible", 0)),
            reverse=True,
        )
        for prov, st in ordered_provs:
            lines.append(
                f"| {prov} | {st.get('runs_seen', 0)} | {st.get('total_scanned', 0)} | "
                f"{int(round(st.get('live_rate', 0.0) * 100))}% | {st.get('total_eligible', 0)} | "
                f"{st.get('eligible_per_board', 0.0):.3f} | {st.get('eligible_per_min', 0.0):.1f} | "
                f"{st.get('total_rate_limited', 0)} | {next_budgets.get(prov, '-')} |"
            )

    # Persistent multi-day skill gaps (>= 2 distinct days, high confidence >= 3 days)
    skill_gap_days = state.get("skill_gap_days") or {}
    persistent_gaps = sorted(
        [(skill, len(days)) for skill, days in skill_gap_days.items() if isinstance(days, list) and len(days) >= 2],
        key=lambda x: x[1],
        reverse=True,
    )[:8]
    lines.extend(["", "## 4. Persistent Multi-Day Skill-Gap Intelligence"])
    if persistent_gaps:
        for skill, day_count in persistent_gaps:
            tag = "HIGH CONFIDENCE (>=3 days)" if day_count >= 3 else "Emerging (2 days)"
            lines.append(f"- **{skill}** — appeared across **{day_count} distinct days** ({tag})")
    else:
        lines.append("- Collecting multi-day observations; skill gaps are promoted once observed across >= 2 distinct days.")

    gaps = scorecard.get("gaps") or []
    if gaps:
        lines.extend(["", "## 5. Detected Gaps & Corrective Guidance"])
        for idx, g in enumerate(gaps, 1):
            lines.append(f"{idx}. {g}")

    return "\n".join(lines) + "\n"


def record_daily_run_and_learn(
    state_path: Path,
    run_snapshot: Dict[str, Any],
    default_boards: int = 40,
    default_mode: str = "sequential",
    output_dir: Optional[Path] = None,
    now_utc: Optional[datetime.datetime] = None,
    dry_run: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Executes one full MAPE-K Self-Learning cycle at the end of a daily run:
    loads history -> grades Goal-vs-Actual -> updates multi-day stats -> computes
    tomorrow's bounded adaptive_policy -> atomically saves state & markdown report.

    Dry runs (`dry_run=True` or `run_snapshot["dry_run"]=True`) are strictly isolated:
    they append ONLY to `dry_runs` and NEVER mutate `live_runs`, `runs`,
    `skill_gap_days`, `provider_stats`, `adaptive_policy`, or `decision_log`.
    """
    state = load_learning_state(state_path)
    delivery = run_snapshot.get("delivery") or compute_wat_delivery_metrics(now_utc=now_utc)
    snapshot = dict(run_snapshot)
    is_dry = bool(dry_run) if dry_run is not None else bool(snapshot.get("dry_run", False))
    snapshot["dry_run"] = is_dry
    snapshot["delivery"] = delivery

    prior_live_runs = list(state.get("live_runs") or [])
    scorecard = evaluate_goal_alignment(snapshot, prior_runs=prior_live_runs)
    snapshot["goal_scorecard"] = scorecard

    run_date = str(snapshot.get("date") or delivery.get("wat_date"))
    now_iso = (now_utc or datetime.datetime.now(datetime.timezone.utc)).isoformat()

    if is_dry:
        dry_runs = list(state.get("dry_runs") or []) + [snapshot]
        if len(dry_runs) > MAX_RUN_HISTORY:
            dry_runs = dry_runs[-MAX_RUN_HISTORY:]
        state["dry_runs"] = dry_runs
        # Keep `runs` strictly synced to untouched `live_runs`
        state["live_runs"] = prior_live_runs
        state["runs"] = list(prior_live_runs)
        save_learning_state(state, state_path)

        existing_policy = state.get("adaptive_policy") or {}
        if existing_policy.get("boards_by_provider"):
            next_plan = {
                "boards_by_provider": dict(existing_policy.get("boards_by_provider", {})),
                "rotation_mode": existing_policy.get("rotation_mode", default_mode),
                "reasons": list(existing_policy.get("reasons", [])),
            }
        else:
            next_plan = get_adaptive_discovery_plan(
                state,
                providers=SUPPORTED_ATS_PROVIDERS,
                default_boards=default_boards,
                default_mode=default_mode,
            )
    else:
        live_runs = prior_live_runs + [snapshot]
        if len(live_runs) > MAX_RUN_HISTORY:
            live_runs = live_runs[-MAX_RUN_HISTORY:]
        state["live_runs"] = live_runs
        state["runs"] = list(live_runs)

        # Track distinct dates each missing skill appeared (keeps last 30 distinct dates per skill)
        skill_gap_days: Dict[str, List[str]] = dict(state.get("skill_gap_days") or {})
        for skill in snapshot.get("missing_skills_today") or []:
            clean_skill = str(skill).strip()
            if not clean_skill:
                continue
            days = list(skill_gap_days.get(clean_skill) or [])
            if run_date not in days:
                days.append(run_date)
            skill_gap_days[clean_skill] = days[-30:]
        state["skill_gap_days"] = skill_gap_days

        # Recompute rolling 14-day provider yield stats and next-run adaptive policy
        state["provider_stats"] = _aggregate_provider_stats(live_runs, window=14)
        next_plan = get_adaptive_discovery_plan(
            state,
            providers=SUPPORTED_ATS_PROVIDERS,
            default_boards=default_boards,
            default_mode=default_mode,
        )
        state["adaptive_policy"] = {
            **next_plan,
            "updated_at": now_iso,
        }
        state["updated_at"] = now_iso

        decision_log = list(state.get("decision_log") or [])
        decision_log.append({
            "date": run_date,
            "timestamp": now_iso,
            "goal_score": scorecard["overall_score"],
            "grade": scorecard["grade"],
            "next_rotation_mode": next_plan["rotation_mode"],
            "next_boards_by_provider": next_plan["boards_by_provider"],
            "reasons": next_plan["reasons"],
        })
        state["decision_log"] = decision_log[-30:]

        save_learning_state(state, state_path)

    report_md = render_self_learning_markdown(state, scorecard, next_plan, snapshot)
    report_path = ""
    if output_dir:
        reviews_dir = Path(output_dir) / "workflow_reviews"
        reviews_dir.mkdir(parents=True, exist_ok=True)
        rp = reviews_dir / f"self_learning_report_{run_date}.md"
        rp.write_text(report_md, encoding="utf-8")
        report_path = str(rp.resolve())

    return {
        "dry_run": is_dry,
        "goal_scorecard": scorecard,
        "next_adaptive_policy": next_plan,
        "provider_stats": state["provider_stats"],
        "report_path": report_path,
        "report_markdown": report_md,
        "state_path": str(Path(state_path).resolve()),
    }
