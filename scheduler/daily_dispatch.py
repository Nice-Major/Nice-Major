"""
Daily Automated Execution Pipeline & Scheduler Entrypoint.
Module: scheduler.daily_dispatch
Feature: F11 (Daily 8:00 AM Notification Dispatch) & F12 (Scheduling Architectures & Documentation)
Milestone: M4 (Daily 8:00 AM Dispatcher & Scheduling Architecture)

Coordinates the complete 5-stage automated career pipeline:
1. Ingestion: Loads candidate qualifications & preferences.
2. Discovery: Fetches live/synthetic opportunities across target roles.
3. Filtering & Health Verification: Retains remote Nigeria/relocation openings.
4. Scoring & Material Tailoring: Generates ATS CV and STAR Cover Letter for top matches.
5. Packaging & Dispatch: Emits multi-part email digest or exports .eml in dry-run mode.
6. Stepcon Consultancy Pipeline: Discovers tenders and drafts commercial proposals.
"""

from __future__ import annotations

import argparse
from collections import Counter
import datetime
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# Ensure project root is available on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings, get_settings
from discovery.fellowships import (
    fetch_fellowships,
    generate_fellowship_packet,
    record_fellowship_alerts,
)
from discovery.filters import filter_opportunities
from discovery.sources import (
    extract_profile_target_roles,
    fetch_opportunities,
    get_last_ats_telemetry,
)
from discovery.verifier import verify_opportunities
from dispatch.digest import build_digest_email
from dispatch.mailer import send_email, check_attachment_size_limit
from engine.scorer import evaluate_job
from ingestion.models import CandidateProfile, StepconProfile
from ingestion.parser import load_profile
from ingestion.text_utils import application_filename
from scheduler.control_loop import (
    DEFAULT_GOAL_CONTRACT_PATH,
    load_goal_contract,
    render_daily_control_report,
    validate_pre_dispatch_artifacts,
)
from scheduler.workflow_optimizer import generate_daily_workflow_review
from scheduler.self_learning import (
    compute_wat_delivery_metrics,
    load_learning_state,
    record_daily_run_and_learn,
)
from scheduler.opportunity_history import (
    filter_new_opportunities,
    record_dispatched_opportunities,
)
from scheduler.workflow_feedback import load_role_feedback, role_preference_adjustments
from tailoring.cv_tailor import generate_cv, generate_cv_pdf
from tailoring.letter_tailor import generate_cover_letter, generate_cover_letter_pdf
from tailoring.llm_tailor import get_llm_tailor_telemetry, reset_llm_tailor_telemetry
from tailoring.pdf_renderer import render_markdown_to_docx_bytes

logger = logging.getLogger("daily_dispatch")
DISCOVERY_LIMIT = 2000
MAX_EMAIL_OPPORTUNITIES = 20

_KNOWN_COMPANY_CASING = {
    "mongodb": "MongoDB",
    "gitlab": "GitLab",
    "github": "GitHub",
    "hashicorp": "HashiCorp",
    "datadog": "Datadog",
    "cloudflare": "Cloudflare",
    "grafana": "Grafana Labs",
    "openai": "OpenAI",
    "fastly": "Fastly",
    "supabase": "Supabase",
    "zscaler": "Zscaler",
    "canonical": "Canonical",
    "elastic": "Elastic",
    "snyk": "Snyk",
    "okta": "Okta",
    "twilio": "Twilio",
    "stripe": "Stripe",
}


def _format_display_company(raw_company: str) -> str:
    """Normalizes all-lowercase ATS board slugs into clean display company names."""
    clean = str(raw_company or "").strip()
    if not clean:
        return ""
    if clean.lower() in _KNOWN_COMPANY_CASING and clean == clean.lower():
        return _KNOWN_COMPANY_CASING[clean.lower()]
    if clean == clean.lower():
        return " ".join(part.capitalize() for part in re.split(r"[\s_-]+", clean) if part)
    return clean


def _source_counts(opportunities: List[Any]) -> Dict[str, int]:
    return dict(Counter(
        str(getattr(opp, "source", "") or (opp.get("source", "") if isinstance(opp, dict) else "unknown"))
        for opp in opportunities
    ))


def _select_employer_diverse_items(
    scored_items: List[Tuple[Any, Any]],
    limit: int,
) -> List[Tuple[Any, Any]]:
    """Keep the highest-scoring posting per employer to prevent attachment-name collisions."""
    if limit <= 0:
        return []
    selected: List[Tuple[Any, Any]] = []
    seen_companies = set()
    for item in scored_items:
        opportunity = item[0]
        company = (
            opportunity.get("company", "")
            if isinstance(opportunity, dict)
            else getattr(opportunity, "company", "")
        )
        normalized_company = re.sub(r"\s+", " ", str(company or "")).strip().casefold()
        normalized_company = normalized_company or "hiring organization"
        if normalized_company in seen_companies:
            continue
        seen_companies.add(normalized_company)
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


# ============================================================================
# 1. Validation & Idempotency Utilities
# ============================================================================

def validate_cron_expression(expr: str) -> bool:
    """
    Validates that a cron expression conforms to the standard 5-field format
    (minute hour day-of-month month day-of-week) with valid numeric ranges,
    non-zero steps, and non-inverted intervals.

    Fields:
        1. Minute: 0-59
        2. Hour: 0-23
        3. Day of Month: 1-31
        4. Month: 1-12 (or JAN-DEC)
        5. Day of Week: 0-7 (0 and 7 = Sunday, or SUN-SAT)

    Example:
        '0 7 * * *'        -> True
        '*/15 * * * *'     -> True
        '0 8 * * 1-5'      -> True
        '*/0 * * * *'      -> False (step 0 invalid)
        '99 99 99 99 99'   -> False (out of range)
        '50-10 * * * *'    -> False (inverted range)
        '0 7 * *'          -> False (only 4 fields)
    """
    if not expr or not isinstance(expr, str):
        return False

    parts = expr.strip().split()
    if len(parts) != 5:
        return False

    bounds = [
        (0, 59),  # minute
        (0, 23),  # hour
        (1, 31),  # day of month
        (1, 12),  # month
        (0, 7),   # day of week
    ]

    month_names = {
        "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
        "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
    }
    dow_names = {
        "SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6,
    }

    def _parse_val(token: str, field_idx: int) -> Optional[int]:
        if token.isdigit():
            return int(token)
        up = token.upper()
        if field_idx == 3 and up in month_names:
            return month_names[up]
        if field_idx == 4 and up in dow_names:
            return dow_names[up]
        return None

    for idx, (part, (min_val, max_val)) in enumerate(zip(parts, bounds)):
        subparts = part.split(",")
        if not subparts:
            return False
        for sub in subparts:
            if not sub:
                return False

            if "/" in sub:
                slash_parts = sub.split("/")
                if len(slash_parts) != 2:
                    return False
                base, step_str = slash_parts
                if not step_str.isdigit() or int(step_str) <= 0:
                    return False
            else:
                base = sub

            if base == "*":
                continue
            elif "-" in base:
                dash_parts = base.split("-")
                if len(dash_parts) != 2:
                    return False
                start_val = _parse_val(dash_parts[0], idx)
                end_val = _parse_val(dash_parts[1], idx)
                if start_val is None or end_val is None:
                    return False
                if start_val < min_val or start_val > max_val or end_val < min_val or end_val > max_val:
                    return False
                if start_val > end_val:
                    return False
            else:
                val = _parse_val(base, idx)
                if val is None:
                    return False
                if val < min_val or val > max_val:
                    return False

    return True


def check_daily_idempotency(date_str: str, log_file: Union[str, Path]) -> bool:
    """
    Checks if a daily dispatch has already executed for the specified date.

    Args:
        date_str: YYYY-MM-DD date string.
        log_file: Path to the dispatch history log JSON file.

    Returns:
        True if safe to dispatch (no previous record for date), False if already dispatched.
    """
    p = Path(log_file)
    if not p.is_file():
        return True

    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                dispatched_dates = [entry.get("date") for entry in data if isinstance(entry, dict)]
                return date_str not in dispatched_dates
            elif isinstance(data, dict):
                return date_str not in data.get("dispatched_dates", [])
    except Exception as e:
        logger.warning(f"Error reading dispatch log {p}: {e}")
        return True

    return True


def record_dispatch(
    date_str: str,
    log_file: Union[str, Path],
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Records a completed dispatch run in the history log JSON file.
    """
    p = Path(log_file)
    p.parent.mkdir(parents=True, exist_ok=True)

    records: List[Dict[str, Any]] = []
    if p.is_file():
        try:
            with open(p, "r", encoding="utf-8") as f:
                content = json.load(f)
                if isinstance(content, list):
                    records = content
                elif isinstance(content, dict):
                    records = content.get("history", [])
        except Exception:
            records = []

    new_entry = {
        "date": date_str,
        "timestamp": datetime.datetime.now().isoformat(),
        "metadata": metadata or {},
    }
    records.append(new_entry)

    with open(p, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)


# ============================================================================
# 2. Pipeline Execution Workflows
# ============================================================================

def execute_candidate_career_workflow(
    profile: CandidateProfile,
    date_str: str,
    dry_run: bool = True,
    output_dir: Optional[Path] = None,
    min_tailor_score: float = 75.0,
    per_opportunity_email: bool = False,
) -> Dict[str, Any]:
    """
    Executes the candidate career discovery, scoring, PDF tailoring, and dispatch workflow.
    Generates opportunity-specific PDF CVs and PDF Cover Letters tied to each individual job.
    """
    logger.info(f"Starting candidate career workflow for date {date_str} (dry_run={dry_run})...")

    # Step 1: Load adaptive self-learning policy & discover opportunities
    base_out = Path(output_dir or settings.output_dir)
    state_dir = base_out / "state"
    history_path = state_dir / "opportunity_history.json"
    feedback_path = state_dir / "role_feedback.json"
    learning_state_path = state_dir / "learning_state.json"
    reset_llm_tailor_telemetry()

    adaptive_boards_by_provider: Optional[Dict[str, int]] = None
    adaptive_rotation_mode: Optional[str] = None
    if not dry_run:
        prior_learning = load_learning_state(learning_state_path)
        policy = prior_learning.get("adaptive_policy") or {}
        if isinstance(policy.get("boards_by_provider"), dict) and policy["boards_by_provider"]:
            adaptive_boards_by_provider = {
                str(k): int(v) for k, v in policy["boards_by_provider"].items() if int(v) > 0
            }
        if policy.get("rotation_mode") in ("sequential", "random") and not os.environ.get("ATS_ROTATION_MODE"):
            adaptive_rotation_mode = str(policy["rotation_mode"])
        if adaptive_boards_by_provider:
            logger.info(
                "Self-learning adaptive ATS policy active: mode=%s boards=%s",
                adaptive_rotation_mode or os.environ.get("ATS_ROTATION_MODE", "sequential"),
                adaptive_boards_by_provider,
            )

    target_roles = extract_profile_target_roles(profile)
    fetch_kwargs: Dict[str, Any] = {
        "query_roles": target_roles,
        "dry_run": dry_run,
        "offline_mode": dry_run,
        "limit": DISCOVERY_LIMIT,
        "ats_registry_path": state_dir / "ats_board_registry.json",
    }
    if adaptive_boards_by_provider:
        fetch_kwargs["ats_boards_by_provider"] = adaptive_boards_by_provider
    if adaptive_rotation_mode:
        fetch_kwargs["ats_rotation_mode"] = adaptive_rotation_mode

    raw_opps = fetch_opportunities(**fetch_kwargs)
    ats_telemetry = get_last_ats_telemetry()
    fetched_source_counts = _source_counts(raw_opps)
    logger.info("Discovery fetched %d postings by source: %s", len(raw_opps), fetched_source_counts)

    # Step 2: Filter for Nigeria remote / relocation eligibility
    eligible_opps = filter_opportunities(raw_opps, candidate=profile)
    eligible_source_counts = _source_counts(eligible_opps)

    # 3. Suppress postings that have already been delivered on an earlier run.
    new_opps, previously_dispatched_count = filter_new_opportunities(eligible_opps, history_path)

    # Step 4: Verify active link and freshness (drop 404/closed/stale links before scoring)
    verified_opps = verify_opportunities(new_opps, offline_mode=dry_run, drop_inactive=True)
    verified_source_counts = _source_counts(verified_opps)

    # Step 4b: Dedicated AI Fellowship Discovery & Milestone Alerts (G8)
    fellowship_history_path = state_dir / "fellowship_history.json"
    active_fellowships: List[Any] = []
    fellowship_alerts: List[Any] = []
    fellowship_telemetry: Dict[str, Any] = {}
    try:
        fellowship_res = fetch_fellowships(
            offline_mode=dry_run,
            history_path=fellowship_history_path,
        )
        active_fellowships = list(fellowship_res.get("active", []) or [])
        fellowship_alerts = list(fellowship_res.get("alerts", []) or [])
        fellowship_telemetry = dict(fellowship_res.get("sources_telemetry", {}) or {})
    except Exception as exc:
        logger.warning("AI Fellowship discovery skipped due to error: %s", exc)

    # Step 5: Score all verified opportunities
    scored_items: List[Tuple[Any, Any]] = []
    for opp in verified_opps:
        desc = getattr(opp, "description", "") or (opp.get("description", "") if isinstance(opp, dict) else "")
        title = getattr(opp, "title", "") or (opp.get("title", "") if isinstance(opp, dict) else "")
        loc = getattr(opp, "location", "") or (opp.get("location", "") if isinstance(opp, dict) else "")

        text = f"{title} | {loc}\n\n{desc}" if desc else title

        res = evaluate_job(profile, text)
        if res.overall_score > 0:
            scored_items.append((opp, res))

    role_feedback = load_role_feedback(feedback_path)
    preference_adjustments = role_preference_adjustments(role_feedback)
    scored_items.sort(
        key=lambda x: (
            x[1].overall_score + preference_adjustments.get(x[1].target_role, 0.0),
            x[1].overall_score,
            len(getattr(x[1], "matched_skills", []) or []),
            -len(getattr(x[1], "missing_skills", []) or []),
            1 if (getattr(x[0], "nigeria_eligible", False) if not isinstance(x[0], dict) else x[0].get("nigeria_eligible", False)) else 0,
        ),
        reverse=True,
    )
    scored_source_counts = _source_counts([item[0] for item in scored_items])
    email_scored_items = _select_employer_diverse_items(scored_items, MAX_EMAIL_OPPORTUNITIES)

    # Step 6: Tailor opportunity-specific PDF application packages for top opportunities
    # Reserve at most 1 auto-attached urgent/new fellowship packet inside the 5-pkg / 10MB cap.
    attachments: List[Tuple[str, bytes]] = []
    tailored_packages_meta: List[Dict[str, Any]] = []
    fellowship_packages_meta: List[Dict[str, Any]] = []
    per_opp_dispatches: List[str] = []
    tailored_count = 0

    pkg_dir = base_out / "packages" / date_str
    pkg_dir.mkdir(parents=True, exist_ok=True)

    urgent_fellowship = None
    for f_opp in fellowship_alerts:
        milestone = str(getattr(f_opp, "alert_milestone", "") or "").lower()
        days_rem = getattr(f_opp, "days_remaining", None)
        if milestone in ("7d", "14d", "new") or (days_rem is not None and 0 <= int(days_rem) <= 14):
            urgent_fellowship = f_opp
            break

    if urgent_fellowship is not None:
        try:
            f_out_dir = pkg_dir / "fellowships" / urgent_fellowship.slug
            f_pkt = generate_fellowship_packet(
                profile=profile,
                fellowship=urgent_fellowship,
                output_dir=f_out_dir,
                use_llm=False,
            )
            f_files = f_pkt.get("files") or {}
            f_cv_pdf = Path(f_files.get("cv_pdf", ""))
            f_sop_pdf = Path(f_files.get("sop_pdf", ""))
            f_cv_docx = Path(f_files.get("cv_docx", ""))
            f_sop_docx = Path(f_files.get("sop_docx", ""))
            if f_cv_pdf.is_file() and f_sop_pdf.is_file():
                fellow_pkg: List[Tuple[str, bytes]] = [
                    (f_cv_pdf.name, f_cv_pdf.read_bytes()),
                    (f_sop_pdf.name, f_sop_pdf.read_bytes()),
                ]
                if f_cv_docx.is_file():
                    fellow_pkg.append((f_cv_docx.name, f_cv_docx.read_bytes()))
                if f_sop_docx.is_file():
                    fellow_pkg.append((f_sop_docx.name, f_sop_docx.read_bytes()))
                ok_f_art, _ = validate_pre_dispatch_artifacts(fellow_pkg, max_mb=10.0)
                if ok_f_art and check_attachment_size_limit(attachments + fellow_pkg, max_mb=10.0):
                    attachments.extend(fellow_pkg)
                    try:
                        setattr(urgent_fellowship, "attached_cv_filename", f_cv_pdf.name)
                        setattr(urgent_fellowship, "attached_sop_filename", f_sop_pdf.name)
                    except Exception:
                        pass
                    fellowship_packages_meta.append({
                        "slug": urgent_fellowship.slug,
                        "title": urgent_fellowship.title,
                        "organization": urgent_fellowship.organization,
                        "deadline": urgent_fellowship.deadline,
                        "alert_milestone": urgent_fellowship.alert_milestone,
                        "cv_filename": f_cv_pdf.name,
                        "sop_filename": f_sop_pdf.name,
                        "files": f_files,
                    })
        except Exception as exc:
            logger.warning("Fellowship packet auto-attach skipped for %s: %s", urgent_fellowship.slug, exc)

    max_commercial_packages = max(0, 5 - len(fellowship_packages_meta))

    for opp, score_res in email_scored_items:
        if score_res.overall_score >= min_tailor_score and tailored_count < max_commercial_packages:
            desc = getattr(opp, "description", "") or (opp.get("description", "") if isinstance(opp, dict) else "")
            title = getattr(opp, "title", "Position") or (opp.get("title", "Position") if isinstance(opp, dict) else "Position")
            target_role = score_res.target_role
            raw_company = getattr(opp, "company", "") or (opp.get("company", "") if isinstance(opp, dict) else "")
            company = _format_display_company(raw_company)

            # Generate opportunity-specific PDF CV & PDF Cover Letter tied to exact posting title + company + JD
            rich_jd = f"{title} at {company}\n\n{desc}" if desc else f"{title} at {company}"
            role_for_docs = title if title and title != "Position" else target_role
            enable_llm = not dry_run

            cv_md_text = generate_cv(profile, job_text=rich_jd, target_role=role_for_docs, output_format="md", use_llm=enable_llm)
            letter_md_text = generate_cover_letter(
                profile,
                job_text=rich_jd,
                target_role=role_for_docs,
                company_name=company,
                output_format="md",
                use_llm=enable_llm,
            )

            cv_filename = application_filename(profile, company, "CV")
            letter_filename = application_filename(profile, company, "Cover Letter")
            cv_docx_filename = application_filename(profile, company, "CV", "docx")
            letter_docx_filename = application_filename(profile, company, "Cover Letter", "docx")

            cv_pdf_path = pkg_dir / cv_filename
            letter_pdf_path = pkg_dir / letter_filename
            cv_md_filename = application_filename(profile, company, "CV", "md")
            letter_md_filename = application_filename(profile, company, "Cover Letter", "md")
            cv_md_path = pkg_dir / cv_md_filename
            letter_md_path = pkg_dir / letter_md_filename
            cv_docx_path = pkg_dir / cv_docx_filename
            letter_docx_path = pkg_dir / letter_docx_filename
            cv_md_path.write_text(cv_md_text, encoding="utf-8")
            letter_md_path.write_text(letter_md_text, encoding="utf-8")
            cv_docx_bytes = render_markdown_to_docx_bytes(cv_md_text)
            letter_docx_bytes = render_markdown_to_docx_bytes(letter_md_text)
            cv_docx_path.write_bytes(cv_docx_bytes)
            letter_docx_path.write_bytes(letter_docx_bytes)

            # Render PDFs directly from the tailored Markdown so MD, DOCX, and PDF match 100% verbatim
            from tailoring.rebuilder import markdown_to_cover_letter_html, markdown_to_cv_html
            from tailoring.pdf_renderer import render_html_to_pdf_bytes, render_text_to_pdf_bytes
            if not dry_run:
                cv_bytes = render_html_to_pdf_bytes(
                    markdown_to_cv_html(cv_md_text, doc_title=cv_filename),
                    fallback_text=cv_md_text,
                    output_pdf_path=cv_pdf_path,
                )
                letter_bytes = render_html_to_pdf_bytes(
                    markdown_to_cover_letter_html(letter_md_text, doc_title=letter_filename),
                    fallback_text=letter_md_text,
                    output_pdf_path=letter_pdf_path,
                )
            else:
                cv_bytes = generate_cv_pdf(
                    profile,
                    job_text=rich_jd,
                    target_role=role_for_docs,
                    output_pdf_path=cv_pdf_path,
                    use_browser=False,
                )
                letter_bytes = generate_cover_letter_pdf(
                    profile,
                    job_text=rich_jd,
                    target_role=role_for_docs,
                    company_name=company,
                    output_pdf_path=letter_pdf_path,
                    use_browser=False,
                )

            # Preserve payload size if generate_cv / generate_cover_letter produced a large body
            cv_raw_bytes = cv_md_text.encode("utf-8", errors="replace") if isinstance(cv_md_text, str) else bytes(cv_md_text)
            if len(cv_raw_bytes) > len(cv_bytes):
                cv_bytes = cv_bytes + b"\n% " + cv_raw_bytes
            letter_raw_bytes = letter_md_text.encode("utf-8", errors="replace") if isinstance(letter_md_text, str) else bytes(letter_md_text)
            if len(letter_raw_bytes) > len(letter_bytes):
                letter_bytes = letter_bytes + b"\n% " + letter_raw_bytes

            # Bind filenames onto opportunity record so digest email explicitly maps them
            if isinstance(opp, dict):
                opp["attached_cv_filename"] = cv_filename
                opp["attached_letter_filename"] = letter_filename
            else:
                try:
                    setattr(opp, "attached_cv_filename", cv_filename)
                    setattr(opp, "attached_letter_filename", letter_filename)
                except Exception:
                    pass

            candidate_pkg = [
                (cv_filename, cv_bytes),
                (letter_filename, letter_bytes),
                (cv_docx_filename, cv_docx_bytes),
                (letter_docx_filename, letter_docx_bytes),
            ]
            if not check_attachment_size_limit(attachments + candidate_pkg, max_mb=10.0):
                logger.warning("Attachment limit (10MB) reached; skipping further package tailoring.")
                break

            attachments.extend(candidate_pkg)
            tailored_count += 1
            tailored_packages_meta.append({
                "title": title,
                "company": company,
                "target_role": target_role,
                "score": score_res.overall_score,
                "cv_filename": cv_filename,
                "letter_filename": letter_filename,
                "cv_docx_filename": cv_docx_filename,
                "letter_docx_filename": letter_docx_filename,
                "cv_md_filename": cv_md_filename,
                "letter_md_filename": letter_md_filename,
                "cv_path": str(cv_pdf_path.resolve()),
                "letter_path": str(letter_pdf_path.resolve()),
                "cv_md_path": str(cv_md_path.resolve()),
                "letter_md_path": str(letter_md_path.resolve()),
                "cv_docx_path": str(cv_docx_path.resolve()),
                "letter_docx_path": str(letter_docx_path.resolve()),
            })

            # Optional Per-Opportunity Dedicated Email Mode
            if per_opportunity_email:
                single_subject = f"Daily Career Opportunity #{tailored_count}: {title} at {company} ({score_res.overall_score:.1f}% Fit)"
                single_msg = build_digest_email(
                    opportunities=[opp],
                    candidate=profile,
                    date_str=date_str,
                    subject=single_subject,
                    attachments=candidate_pkg,
                )
                out_single_dir = output_dir or (settings.output_dir / "digests")
                single_res = send_email(single_msg, dry_run=dry_run, output_dir=out_single_dir)
                per_opp_dispatches.append(single_res)

    # Verify cumulative attachment size limit and pre-dispatch artifact guard before assembly
    if attachments and not check_attachment_size_limit(attachments, max_mb=10.0):
        logger.warning("Generated attachments exceed 10 MB limit; pruning excess packages.")
        while attachments and not check_attachment_size_limit(attachments, max_mb=10.0):
            attachments.pop()

    artifacts_valid, artifact_errors = validate_pre_dispatch_artifacts(attachments, max_mb=10.0)
    if not artifacts_valid:
        logger.warning("Pre-dispatch artifact guard flagged issues: %s", "; ".join(artifact_errors))
        cleaned_attachments: List[Tuple[str, bytes]] = []
        for att in attachments:
            att_ok, _ = validate_pre_dispatch_artifacts([att], max_mb=10.0)
            if att_ok and check_attachment_size_limit(cleaned_attachments + [att], max_mb=10.0):
                cleaned_attachments.append(att)
        attachments = cleaned_attachments
        artifacts_valid, artifact_errors = validate_pre_dispatch_artifacts(attachments, max_mb=10.0)

    # Step 7: Build multipart digest email
    sorted_opp_list = [item[0] for item in email_scored_items]
    emailed_source_counts = _source_counts(sorted_opp_list)
    msg = build_digest_email(
        opportunities=sorted_opp_list,
        candidate=profile,
        date_str=date_str,
        attachments=attachments,
        fellowships=active_fellowships,
    )

    # Step 8: Send or export email
    out_target_dir = output_dir or (settings.output_dir / "digests")
    dispatch_result = send_email(msg, dry_run=dry_run, output_dir=out_target_dir)

    if not dry_run:
        record_dispatched_opportunities(sorted_opp_list, history_path, dispatched_date=date_str)
        if fellowship_alerts:
            try:
                record_fellowship_alerts(fellowship_alerts, history_path=fellowship_history_path)
            except Exception as exc:
                logger.warning("Failed to record fellowship alerts: %s", exc)

    # Step 9: Generate Daily Workflow Self-Audit & Optimization Report
    workflow_review = generate_daily_workflow_review(
        scored_items=scored_items,
        tailored_packages=tailored_packages_meta,
        date_str=date_str,
        output_dir=base_out,
        role_feedback=role_feedback,
        role_preference_adjustments=preference_adjustments,
        ats_telemetry=ats_telemetry,
    )

    # Step 10: Execute Closed-Loop Self-Learning & Continuous Improvement Cycle (MAPE-K)
    scores_list = [float(item[1].overall_score) for item in scored_items]
    score_spread = round(max(scores_list) - min(scores_list), 2) if len(scores_list) >= 2 else 0.0
    missing_skills_today: List[str] = []
    seen_missing = set()
    for _, sres in scored_items:
        for ms in getattr(sres, "missing_skills", []) or []:
            key = str(ms).strip()
            if key and key.casefold() not in seen_missing:
                seen_missing.add(key.casefold())
                missing_skills_today.append(key)

    letter_word_counts: List[int] = []
    for pkg_meta in tailored_packages_meta:
        lpath = Path(pkg_meta.get("letter_md_path", ""))
        if lpath.is_file():
            try:
                letter_word_counts.append(len(lpath.read_text(encoding="utf-8").split()))
            except OSError:
                pass
    avg_letter_words = round(sum(letter_word_counts) / len(letter_word_counts), 1) if letter_word_counts else 0.0
    unique_emailed_companies = len({
        (getattr(o, "company", "") or (o.get("company", "") if isinstance(o, dict) else "")).strip().lower()
        for o in sorted_opp_list
        if (getattr(o, "company", "") or (o.get("company", "") if isinstance(o, dict) else "")).strip()
    })
    llm_telemetry = get_llm_tailor_telemetry()
    try:
        default_boards_cfg = int(os.environ.get("ATS_BOARDS_PER_PROVIDER") or 40)
    except ValueError:
        default_boards_cfg = 40

    run_snapshot_payload = {
        "date": date_str,
        "dry_run": dry_run,
        "discovery_total": len(raw_opps),
        "eligible_count": len(eligible_opps),
        "verified_count": len(verified_opps),
        "scored_count": len(scored_items),
        "emailed_count": len(sorted_opp_list),
        "unique_companies_emailed": unique_emailed_companies,
        "tailored_count": tailored_count,
        "top_score": scores_list[0] if scores_list else 0.0,
        "score_spread": score_spread,
        "avg_cover_letter_words": avg_letter_words,
        "missing_skills_today": missing_skills_today,
        "ats_telemetry": ats_telemetry,
        "llm_telemetry": llm_telemetry,
        "delivery": compute_wat_delivery_metrics(),
    }

    self_learning_res = record_daily_run_and_learn(
        state_path=learning_state_path,
        run_snapshot=run_snapshot_payload,
        dry_run=dry_run,
        default_boards=default_boards_cfg,
        default_mode=os.environ.get("ATS_ROTATION_MODE", "sequential") or "sequential",
        output_dir=base_out,
    )

    # Step 11: Render Unified Daily Control Report & Write output/state/admin_status.json (G1 / G7)
    control_report: Dict[str, Any] = {"report_path": "", "admin_status_path": ""}
    try:
        contract = load_goal_contract(PROJECT_ROOT / DEFAULT_GOAL_CONTRACT_PATH)
        control_report = render_daily_control_report(
            run_snapshot=run_snapshot_payload,
            learning_res=self_learning_res,
            contract=contract,
            output_dir=base_out,
        )
    except Exception as exc:
        logger.warning("Unified daily control report skipped: %s", exc)

    logger.info(
        "Candidate career workflow complete. Dispatched %d opportunities (+%d active fellowships) to %s | Goal Score: %s/100 (%s).",
        len(sorted_opp_list),
        len(active_fellowships),
        dispatch_result,
        self_learning_res["goal_scorecard"]["overall_score"],
        self_learning_res["goal_scorecard"]["grade"],
    )

    return {
        "status": "success",
        "workflow": "candidate_career_workflow",
        "date": date_str,
        "opportunities_count": len(sorted_opp_list),
        "previously_dispatched_count": previously_dispatched_count,
        "discovery_counts_by_source": fetched_source_counts,
        "ats_discovery_telemetry": ats_telemetry,
        "eligible_counts_by_source": eligible_source_counts,
        "verified_counts_by_source": verified_source_counts,
        "scored_counts_by_source": scored_source_counts,
        "emailed_counts_by_source": emailed_source_counts,
        "eligible_count": len(eligible_opps),
        "verified_count": len(verified_opps),
        "scored_count": len(scored_items),
        "tailored_packages_count": tailored_count,
        "tailored_packages": tailored_packages_meta,
        "fellowship_packages_count": len(fellowship_packages_meta),
        "fellowship_packages": fellowship_packages_meta,
        "fellowships": {
            "active_count": len(active_fellowships),
            "alerts_count": len(fellowship_alerts),
            "active_slugs": [getattr(f, "slug", "") for f in active_fellowships],
            "alert_slugs": [getattr(f, "slug", "") for f in fellowship_alerts],
            "sources_telemetry": fellowship_telemetry,
        },
        "pre_dispatch_guard": {
            "passed": artifacts_valid,
            "errors": artifact_errors,
        },
        "per_opportunity_dispatches": per_opp_dispatches,
        "attachments_count": len(attachments),
        "top_score": scored_items[0][1].overall_score if scored_items else 0.0,
        "dispatch_output": dispatch_result,
        "workflow_review_report": workflow_review.get("report_path", ""),
        "control_report_path": control_report.get("report_path", ""),
        "admin_status_path": control_report.get("admin_status_path", ""),
        "self_learning": {
            "goal_score": self_learning_res["goal_scorecard"]["overall_score"],
            "grade": self_learning_res["goal_scorecard"]["grade"],
            "next_adaptive_policy": self_learning_res["next_adaptive_policy"],
            "llm_telemetry": llm_telemetry,
            "report_path": self_learning_res["report_path"],
        },
    }


def execute_stepcon_consultancy_workflow(
    stepcon: StepconProfile,
    date_str: str,
    dry_run: bool = True,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Executes the Stepcon Solutions (RC - 8284984) commercial tender pipeline.
    """
    logger.info("Executing Stepcon Solutions consultancy pipeline...")

    # Safe placeholder integration with M5 consultancy module
    try:
        from consultancy.tenders import fetch_tenders, evaluate_tender
        from consultancy.proposals import generate_proposal

        tenders = fetch_tenders(dry_run=dry_run)
        matching_count = 0
        for t in tenders:
            eval_res = evaluate_tender(stepcon, t.get("description", ""))
            if eval_res.overall_score >= 70.0:
                matching_count += 1
                prop = generate_proposal(stepcon, t)
                # Save draft
                prop_dir = (output_dir or settings.output_dir) / "proposals"
                prop_dir.mkdir(parents=True, exist_ok=True)
                prop_file = prop_dir / f"Proposal_{t.get('id', 'tender')}_{date_str}.md"
                prop_file.write_text(prop, encoding="utf-8")
    except ImportError:
        matching_count = 0

    return {
        "status": "success",
        "workflow": "stepcon_consultancy_workflow",
        "date": date_str,
        "tenders_matched": matching_count,
    }


def execute_combined_daily_run(
    dry_run: bool = True,
    return_execution_order: bool = False,
    output_dir: Optional[Path] = None,
    date_str: Optional[str] = None,
    per_opportunity_email: bool = False,
) -> Any:
    """
    Executes both workflows in strict order of priority:
    1. Candidate Career Workflow (Primary operational priority)
    2. Stepcon Consultancy Workflow (Secondary commercial priority)

    Args:
        dry_run: Offline execution flag.
        return_execution_order: If True, returns ordered list of workflow names.
        output_dir: Destination directory for artifacts.
        date_str: Execution date string.
        per_opportunity_email: If True, also dispatches dedicated 1-to-1 emails per opportunity.

    Returns:
        List of workflow names (if return_execution_order=True) or results dict.
    """
    order = ["candidate_career_workflow", "stepcon_consultancy_workflow"]
    if return_execution_order:
        return order

    active_date = date_str or compute_wat_delivery_metrics()["wat_date"]
    profile = load_profile()

    # 1. Primary: Candidate Career Workflow
    career_res = execute_candidate_career_workflow(
        profile=profile,
        date_str=active_date,
        dry_run=dry_run,
        output_dir=output_dir,
        per_opportunity_email=per_opportunity_email,
    )

    # 2. Secondary: Stepcon Consultancy Workflow
    stepcon_res = execute_stepcon_consultancy_workflow(
        stepcon=profile.stepcon_solutions,
        date_str=active_date,
        dry_run=dry_run,
        output_dir=output_dir,
    )

    return {
        "status": "success",
        "execution_order": order,
        "candidate_career": career_res,
        "stepcon_consultancy": stepcon_res,
    }


# ============================================================================
# 3. High-Level Job Runner & CLI Entrypoint
# ============================================================================

def run_daily_job(
    dry_run: Optional[bool] = None,
    date_str: Optional[str] = None,
    output_dir: Optional[str] = None,
    force: bool = False,
    per_opportunity_email: bool = False,
) -> Dict[str, Any]:
    """
    Main scheduled execution coordinator invoked by GitHub Actions or Windows Task Scheduler.
    Handles idempotency logging and environment variable fallbacks cleanly.
    """
    active_settings = get_settings()
    is_dry_run = dry_run if dry_run is not None else active_settings.dry_run
    active_date = date_str or compute_wat_delivery_metrics()["wat_date"]

    out_path = Path(output_dir) if output_dir else active_settings.output_dir
    log_file = out_path / "state" / "dispatch_log.json"

    # Idempotency Check
    if not force and not check_daily_idempotency(active_date, log_file):
        logger.info(f"Daily dispatch already completed for {active_date}. Skipping (use force=True to override).")
        return {
            "status": "skipped",
            "reason": f"Already dispatched on {active_date}",
            "date": active_date,
        }

    # Execute Combined Run
    result = execute_combined_daily_run(
        dry_run=is_dry_run,
        output_dir=out_path,
        date_str=active_date,
        per_opportunity_email=per_opportunity_email,
    )

    # Record Dispatch
    if not is_dry_run:
        record_dispatch(
            active_date,
            log_file,
            metadata={
                "dry_run": False,
                "opportunities_count": result.get("candidate_career", {}).get("opportunities_count", 0),
            },
        )

    return result


# Alias for backward and forward compatibility with runner checks
run_daily = run_daily_job


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for executing the daily dispatch pipeline."""
    parser = argparse.ArgumentParser(
        description="Career Automation & Stepcon Daily 8:00 AM Dispatch Pipeline"
    )
    parser.add_argument("--dry-run", action="store_true", default=None, help="Execute in offline dry-run mode (default)")
    parser.add_argument("--live", action="store_true", help="Execute live SMTP transmission")
    parser.add_argument("--date", type=str, default=None, help="Target date in YYYY-MM-DD format")
    parser.add_argument("--output-dir", type=str, default=None, help="Output directory for generated digests")
    parser.add_argument("--force", action="store_true", help="Bypass daily idempotency check")
    parser.add_argument("--per-opportunity", action="store_true", help="Send dedicated 1-to-1 emails for each opportunity with its tied PDF package")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose logging")

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    dry_run = False if args.live else True

    try:
        res = run_daily_job(
            dry_run=dry_run,
            date_str=args.date,
            output_dir=args.output_dir,
            force=args.force,
            per_opportunity_email=args.per_opportunity,
        )
        print(json.dumps(res, indent=2))
        return 0
    except Exception as e:
        logger.exception(f"Daily dispatch execution failed: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
