"""
Interactive On-Demand Evaluation, Tailoring, Apply & Audit Command-Line Interface.
Module: cli.main
Feature: F13 (Interactive On-Demand Evaluation CLI & Multi-Channel Ingestion)
Milestone: M5 (Interactive CLI & Stepcon Solutions Pipeline)

Subcommands:
- eval: On-demand job evaluation from text, file, URL, clipboard, or stdin against candidate profile.
- tailor: On-demand CV and cover letter tailoring (PDF, Markdown, HTML, TXT) for a specific job description.
- apply: End-to-end 1-step workflow (ingest from URL/paste/dropzone -> evaluate -> generate PDF CV & Cover Letter -> succinct instructions & optional email).
- digest: Generate or dispatch on-demand daily career opportunity digest (consolidated or per-opportunity email mode).
- audit: Run the Daily Workflow Self-Review & Optimization Engine audit.
- stepcon: Stepcon Solutions (RC - 8284984) B2B tender discovery, evaluation, and proposals.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings, settings
from engine.scorer import evaluate_job, MatchResult
from ingestion.job_fetcher import (
    FetchedJobInput,
    fetch_job_from_url,
    read_clipboard_text,
    resolve_job_input,
)
from ingestion.models import CandidateProfile, StepconProfile
from ingestion.parser import find_profile_data_path, load_profile, load_profile_from_dict
from ingestion.text_utils import application_filename, safe_filename
from tailoring.cv_tailor import generate_cv, generate_cv_pdf, get_cv_filename
from tailoring.letter_tailor import (
    generate_cover_letter,
    generate_cover_letter_pdf,
    get_letter_filename,
)
from tailoring.pdf_renderer import render_markdown_to_docx_bytes
from scheduler.workflow_feedback import (
    CANONICAL_TARGET_ROLES,
    FEEDBACK_OUTCOMES,
    record_role_feedback,
)

logger = logging.getLogger("cli.main")


# ============================================================================
# 1. Argument Parser Definition
# ============================================================================

def create_parser() -> argparse.ArgumentParser:
    """
    Constructs and returns the master ArgumentParser with subparsers:
    eval, tailor, apply, digest, audit, stepcon.
    """
    parser = argparse.ArgumentParser(
        prog="career-automation",
        description="Career Automation & Stepcon Solutions (RC - 8284984) Interactive CLI",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose debug logging")

    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # ------------------------------------------------------------------------
    # Subcommand: eval
    # ------------------------------------------------------------------------
    eval_parser = subparsers.add_parser(
        "eval",
        help="Evaluate candidate suitability against a target job description.",
        description="Evaluate job posting from text, file, URL, clipboard, or stdin; returns numerical fit score and gap analysis.",
    )
    eval_parser.add_argument("--text", type=str, default=None, help="Raw job description text string or URL")
    eval_parser.add_argument("--file", type=str, default=None, help="Path to job description text file")
    eval_parser.add_argument("--url", type=str, default=None, help="Direct job posting URL (Workday, Greenhouse, Lever, etc.)")
    eval_parser.add_argument("--paste", action="store_true", help="Read job description or URL directly from system clipboard")
    eval_parser.add_argument("--role", type=str, default=None, help="Target role lens override (e.g. devops, architect)")
    eval_parser.add_argument("--profile", type=str, default=None, help="Path to custom candidate profile JSON file")
    eval_parser.add_argument("--json", action="store_true", help="Output match results as machine-readable JSON")

    # ------------------------------------------------------------------------
    # Subcommand: tailor
    # ------------------------------------------------------------------------
    tailor_parser = subparsers.add_parser(
        "tailor",
        help="Generate ATS-compliant CV and STAR cover letter (PDF, MD, HTML, TXT) for a job description.",
        description="Tailor resume and cover letter matching role requirements; auto-creates output directories and PDFs.",
    )
    tailor_parser.add_argument("--jd", type=str, default=None, help="Path to job description file, URL, or raw text")
    tailor_parser.add_argument("--file", type=str, default=None, help="Alternative alias for JD text file path")
    tailor_parser.add_argument("--text", type=str, default=None, help="Alternative alias for JD raw text string")
    tailor_parser.add_argument("--url", type=str, default=None, help="Direct job posting URL to fetch and tailor")
    tailor_parser.add_argument("--paste", action="store_true", help="Read job description or URL from system clipboard")
    tailor_parser.add_argument("--role", type=str, default="DevOps Engineer", help="Target role lens for tailoring")
    tailor_parser.add_argument("--output-dir", type=str, default=None, help="Destination directory for generated files")
    tailor_parser.add_argument(
        "--format",
        type=str,
        default="md",
        choices=["pdf", "md", "html", "txt"],
        help="Primary output document format (PDF companion files are always generated)",
    )
    tailor_parser.add_argument("--company", type=str, default="", help="Hiring company name for cover letter & filename personalization")
    tailor_parser.add_argument("--profile", type=str, default=None, help="Path to custom candidate profile JSON file")

    # ------------------------------------------------------------------------
    # Subcommand: apply
    # ------------------------------------------------------------------------
    apply_parser = subparsers.add_parser(
        "apply",
        help="One-step job ingestion (URL, clipboard, dropzone file, or text) -> evaluation -> PDF CV & Cover Letter generation.",
        description=(
            "Ingest a job description from --url, --paste, --file, --text, or data/paste_job_here.txt, "
            "evaluate fit against the Single Source of Truth, and output opportunity-specific PDF CV and Cover Letter "
            "with succinct application instructions."
        ),
    )
    apply_parser.add_argument("--url", type=str, default=None, help="Job posting URL (e.g., Workday, Greenhouse, Lever, LinkedIn)")
    apply_parser.add_argument("--paste", action="store_true", help="Read job description or URL from system clipboard")
    apply_parser.add_argument("--file", type=str, default=None, help="Path to job description file")
    apply_parser.add_argument("--text", type=str, default=None, help="Raw job description text")
    apply_parser.add_argument("--jd", type=str, default=None, help="Fallback JD file, URL, or raw text")
    apply_parser.add_argument("--role", type=str, default=None, help="Optional role lens override (auto-detected if omitted)")
    apply_parser.add_argument("--company", type=str, default=None, help="Optional company name override (auto-detected if omitted)")
    apply_parser.add_argument("--output-dir", type=str, default=None, help="Destination directory for generated PDF package")
    apply_parser.add_argument("--email", action="store_true", help="Dispatch the generated PDF package to candidate email")
    apply_parser.add_argument("--live", action="store_true", help="Execute live SMTP transmission when --email is enabled")
    apply_parser.add_argument("--profile", type=str, default=None, help="Path to custom candidate profile JSON file")
    apply_parser.add_argument("--json", action="store_true", help="Output result summary as JSON")

    # ------------------------------------------------------------------------
    # Subcommand: discover (Cross-Company Multi-ATS Role Search)
    # ------------------------------------------------------------------------
    discover_parser = subparsers.add_parser(
        "discover",
        help="Search across multiple ATS job boards by role title and eligibility filters without specifying company names.",
        description=(
            "Discovers and rotates through companies across Greenhouse, Lever, Ashby, SmartRecruiters, "
            "Workable, and Personio sequentially or randomly using configured target role titles and "
            "eligibility filters. Defaults to offline --dry-run preview; pass --live for live ATS queries."
        ),
    )
    discover_parser.add_argument("--live", action="store_true", help="Query live public ATS endpoints (default is offline dry-run preview)")
    discover_parser.add_argument("--dry-run", action="store_true", default=None, help="Preview planned batches and offline synthetic matches without network calls")
    discover_parser.add_argument("--mode", choices=["sequential", "random"], default="sequential", help="Board rotation mode across companies (sequential or random)")
    discover_parser.add_argument("--seed", type=str, default=None, help="Optional deterministic seed for random rotation mode")
    discover_parser.add_argument(
        "--ats",
        type=str,
        default="greenhouse,lever,ashby,smartrecruiters,workable,personio",
        help="Comma-separated ATS providers to scan",
    )
    discover_parser.add_argument("--role", nargs="+", default=None, help="One or more role titles to search for (defaults to profile-data.json targetTitles)")
    discover_parser.add_argument("--boards", type=int, default=40, help="Maximum company boards to scan per ATS provider in this run")
    discover_parser.add_argument("--limit", type=int, default=30, help="Maximum ranked eligible opportunities to display")
    discover_parser.add_argument("--sync-catalog", action="store_true", help="Force refresh of MIT open ATS company catalogs")
    discover_parser.add_argument("--new-only", action="store_true", help="Suppress postings already recorded in output/state/opportunity_history.json")
    discover_parser.add_argument("--verify-links", action="store_true", help="Run secondary HTTP page verification on matched ATS posting URLs")
    discover_parser.add_argument("--no-save-state", action="store_true", help="Do not update board health or advance rotation cursors in output/state/")
    discover_parser.add_argument("--registry-path", type=str, default=None, help="Override path to ats_board_registry.json")
    discover_parser.add_argument("--profile", type=str, default=None, help="Path to custom candidate profile JSON file")
    discover_parser.add_argument("--json", action="store_true", help="Output discovery telemetry and matched jobs as JSON")

    # ------------------------------------------------------------------------
    # Subcommand: digest
    # ------------------------------------------------------------------------
    digest_parser = subparsers.add_parser(
        "digest",
        help="Generate or dispatch the daily opportunity digest with PDF attachments.",
        description="Execute discovery, filtering, match ranking, PDF generation, workflow audit, and email dispatch.",
    )
    digest_parser.add_argument("--dry-run", action="store_true", default=None, help="Execute in offline dry-run mode (default)")
    digest_parser.add_argument("--live", action="store_true", help="Execute live SMTP transmission")
    digest_parser.add_argument("--date", type=str, default=None, help="Target execution date (YYYY-MM-DD)")
    digest_parser.add_argument("--output-dir", type=str, default=None, help="Output directory for generated digest artifacts")
    digest_parser.add_argument("--force", action="store_true", help="Bypass daily idempotency check")
    digest_parser.add_argument("--limit", type=int, default=10, help="Maximum number of opportunities to include")
    digest_parser.add_argument(
        "--per-opportunity",
        action="store_true",
        help="Send a dedicated email per opportunity (each with its specific PDF CV & Cover Letter) instead of one consolidated email",
    )

    # ------------------------------------------------------------------------
    # Subcommand: audit
    # ------------------------------------------------------------------------
    audit_parser = subparsers.add_parser(
        "audit",
        help="Run the Daily Workflow Self-Review & Optimization Engine audit.",
        description="Inspect Single Source of Truth, historical discovery yield, recurring skill gaps, and PDF telemetry.",
    )
    audit_parser.add_argument("--output-dir", type=str, default=None, help="Directory to save daily workflow audit reports")
    audit_parser.add_argument("--json", action="store_true", help="Output workflow audit report as JSON")

    # ------------------------------------------------------------------------
    # Subcommand: feedback
    # ------------------------------------------------------------------------
    feedback_parser = subparsers.add_parser(
        "feedback",
        help="Record explicit role interest or application outcome feedback.",
        description="Record an aggregate role-level signal; profile facts are never changed automatically.",
    )
    feedback_parser.add_argument("--role", required=True, choices=CANONICAL_TARGET_ROLES)
    feedback_parser.add_argument("--outcome", required=True, choices=FEEDBACK_OUTCOMES)
    feedback_parser.add_argument("--state-file", type=str, default=None, help="Override the feedback state JSON path")

    # ------------------------------------------------------------------------
    # Subcommand: stepcon
    # ------------------------------------------------------------------------
    stepcon_parser = subparsers.add_parser(
        "stepcon",
        help="Stepcon Solutions (RC - 8284984) consultancy tender discovery and proposal pipeline.",
        description="Discover tenders, evaluate commercial RFPs, and generate tailored B2B corporate proposals.",
    )
    stepcon_parser.add_argument("--discover", action="store_true", help="Discover corporate and public tenders")
    stepcon_parser.add_argument("--eval", type=str, default=None, help="Tender description text or file path to evaluate")
    stepcon_parser.add_argument("--text", type=str, default=None, help="Raw tender description text")
    stepcon_parser.add_argument("--file", type=str, default=None, help="Path to tender description file")
    stepcon_parser.add_argument("--proposal", type=str, default=None, help="Generate proposal for tender (accepts file or text)")
    stepcon_parser.add_argument("--client", type=str, default="", help="Client organization name for proposal")
    stepcon_parser.add_argument("--output-dir", type=str, default=None, help="Output directory to save generated proposal")
    stepcon_parser.add_argument("--dry-run", action="store_true", default=True, help="Operate in offline synthetic mode")
    stepcon_parser.add_argument("--json", action="store_true", help="Output results in JSON format")

    # ------------------------------------------------------------------------
    # Subcommand: rebuild (alias: render)
    # ------------------------------------------------------------------------
    rebuild_parser = subparsers.add_parser(
        "rebuild",
        aliases=["render"],
        help="Rebuild opportunity PDFs directly from edited Markdown (.md) or HTML (.html) files.",
        description="Recompiles edited application documents into verified ATS-compliant PDFs with page-budget enforcement.",
    )
    rebuild_parser.add_argument("--opportunity", "-o", type=str, default="Gates_Foundation", help="Opportunity directory name or keyword (e.g. Gates_Foundation)")
    rebuild_parser.add_argument("--file", "-f", type=str, default=None, help="Direct path to an edited .md or .html file")
    rebuild_parser.add_argument("--from", dest="from_format", choices=["md", "html", "all"], default="md", help="Source format to compile from (default: md)")
    rebuild_parser.add_argument("--json", action="store_true", help="Output result summary in JSON format")

    # ------------------------------------------------------------------------
    # Subcommand: correct (alias: patch)
    # ------------------------------------------------------------------------
    correct_parser = subparsers.add_parser(
        "correct",
        aliases=["patch"],
        help="Find and replace text across an opportunity package and immediately recompile PDFs.",
        description="Fix typos or update phrases in .md, .html, and .txt files, and instantly regenerate verified PDFs.",
    )
    correct_parser.add_argument("--find", required=True, type=str, help="Target string or typo to search for")
    correct_parser.add_argument("--replace", required=True, type=str, help="Replacement string")
    correct_parser.add_argument("--opportunity", "-o", type=str, default="Gates_Foundation", help="Target opportunity directory name or pattern (default: Gates_Foundation)")
    correct_parser.add_argument("--profile", action="store_true", help="Also apply correction to the Single Source of Truth profile-data.json")
    correct_parser.add_argument("--json", action="store_true", help="Output result in JSON format")

    # ------------------------------------------------------------------------
    # Subcommand: learn (Self-Learning & Goal-Alignment Inspector)
    # ------------------------------------------------------------------------
    learn_parser = subparsers.add_parser(
        "learn",
        help="Inspect rolling Goal-vs-Actual scorecards, adaptive ATS Bandit budgets, and recurring skill gaps.",
        description="Displays multi-day self-learning telemetry and next-run adaptive discovery parameters.",
    )
    learn_parser.add_argument("--state-file", type=str, default=None, help="Override path to learning_state.json")
    learn_parser.add_argument("--json", action="store_true", help="Output self-learning state and scorecard as JSON")

    # ------------------------------------------------------------------------
    # Subcommand: status (Unified Administrator Goal Matrix & Live Run Summary)
    # ------------------------------------------------------------------------
    status_parser = subparsers.add_parser(
        "status",
        help="Display unified Administrator Goal Matrix (G1..G8) and latest live run telemetry.",
        description="Aggregates declarative goal contract statuses, CI guard health, live vs dry-run learning state, and fellowship alerts.",
    )
    status_parser.add_argument("--state-dir", type=str, default=None, help="Override state directory (default: output/state)")
    status_parser.add_argument("--json", action="store_true", help="Output administrator status as JSON")

    # ------------------------------------------------------------------------
    # Subcommand: check (Deterministic CI & Runtime Contract Guard)
    # ------------------------------------------------------------------------
    check_parser = subparsers.add_parser(
        "check",
        help="Run deterministic CI or runtime contract guard checks (exit 0 on pass, 1 on fail).",
        description="Validates goal_contract.json, profile SSOT, ROLE_TAXONOMY parity, role templates, and generated CV/DOCX hygiene.",
    )
    check_parser.add_argument(
        "--mode",
        choices=["ci", "runtime"],
        default="ci",
        help="Validation mode: 'ci' for repository contracts or 'runtime' for CI + live state/package checks",
    )
    check_parser.add_argument("--state-dir", type=str, default=None, help="Override state directory for runtime checks")
    check_parser.add_argument("--json", action="store_true", help="Output guard check results as JSON")

    # ------------------------------------------------------------------------
    # Subcommand: fellowships (Dedicated AI Fellowship Discovery & Packet Generator)
    # ------------------------------------------------------------------------
    fellowships_parser = subparsers.add_parser(
        "fellowships",
        help="Discover Nigeria/Africa/Global AI Fellowships and generate submission-ready packets.",
        description="Runs Tier B verified cohort watchlist + optional live Tier A feeds, or generates CV + SOP + Portal Guide for a fellowship slug.",
    )
    fellowships_parser.add_argument("--live", action="store_true", help="Query live Tier A structured feeds & check watchlist URL liveness (default: offline watchlist)")
    fellowships_parser.add_argument("--tailor", type=str, default=None, help="Generate a full fellowship packet (CV + SOP + Portal Guide) for the given fellowship slug or keyword")
    fellowships_parser.add_argument("--output-dir", type=str, default=None, help="Destination directory for generated fellowship packet")
    fellowships_parser.add_argument("--sources", type=str, default=None, help="Override path to fellowship-sources.json")
    fellowships_parser.add_argument("--history", type=str, default=None, help="Override path to fellowship_history.json")
    fellowships_parser.add_argument("--profile", type=str, default=None, help="Path to custom candidate profile JSON file")
    fellowships_parser.add_argument("--json", action="store_true", help="Output fellowship results or packet summary as JSON")

    return parser


# ============================================================================
# 2. Subcommand Handlers
# ============================================================================

def _resolve_input_text(
    direct_text: Optional[str],
    file_path: Optional[str],
    fallback_arg: Optional[str] = None,
    url: Optional[str] = None,
    from_clipboard: bool = False,
    check_dropzone: bool = False,
) -> Optional[str]:
    """
    Resolves input text from URL, clipboard, direct string, file path, fallback argument, or dropzone.
    Returns None if an explicitly specified file path does not exist.
    """
    fetched, err = _resolve_fetched_job(
        direct_text=direct_text,
        file_path=file_path,
        fallback_arg=fallback_arg,
        url=url,
        from_clipboard=from_clipboard,
        check_dropzone=check_dropzone,
    )
    if err == "FILE_NOT_FOUND":
        return None
    if fetched and fetched.text.strip():
        return fetched.text.strip()
    return ""


def _resolve_fetched_job(
    direct_text: Optional[str] = None,
    file_path: Optional[str] = None,
    fallback_arg: Optional[str] = None,
    url: Optional[str] = None,
    from_clipboard: bool = False,
    check_dropzone: bool = False,
) -> Tuple[Optional[FetchedJobInput], Optional[str]]:
    """
    Resolves a FetchedJobInput (preserving extracted title, company, url, and text)
    across all supported ingestion channels.
    """
    # 1. Explicit file check for strict error reporting
    if file_path:
        p = Path(file_path)
        if not p.is_file():
            logger.error(f"Input file not found: {file_path}")
            return None, "FILE_NOT_FOUND"

    # 2. If fallback_arg looks like an existing file or URL or raw text
    effective_text = direct_text
    effective_file = file_path
    effective_url = url

    if not effective_text and not effective_file and not effective_url and fallback_arg:
        cand_str = fallback_arg.strip()
        cand_path = Path(cand_str)
        if cand_path.is_file():
            effective_file = cand_str
        elif cand_str.startswith(("http://", "https://")):
            effective_url = cand_str
        else:
            effective_text = cand_str

    active_settings = get_settings()
    dropzone = (active_settings.data_dir / "paste_job_here.txt") if check_dropzone else Path("non_existent_dropzone_xyz")

    fetched = resolve_job_input(
        text=effective_text,
        file_path=effective_file,
        url=effective_url,
        from_clipboard=from_clipboard,
        dropzone_path=dropzone if check_dropzone else None,
    )
    if fetched and fetched.text.strip():
        return fetched, None
    return None, "EMPTY"


def handle_eval(args: argparse.Namespace) -> int:
    """Executes the 'eval' subcommand."""
    if args.file and not Path(args.file).is_file():
        sys.stderr.write(f"Error: Job description file does not exist: {args.file}\n")
        return 1

    fetched, err = _resolve_fetched_job(
        direct_text=args.text,
        file_path=args.file,
        url=getattr(args, "url", None),
        from_clipboard=getattr(args, "paste", False),
    )
    if err == "FILE_NOT_FOUND":
        sys.stderr.write("Error: Specified job description file could not be read.\n")
        return 1

    if not fetched or not fetched.text.strip():
        sys.stderr.write("Error: No job description provided. Specify --text, --file, --url, or --paste.\n")
        return 1

    jd_text = fetched.text

    # Load profile
    try:
        profile = load_profile(args.profile)
    except Exception as e:
        sys.stderr.write(f"Error loading candidate profile: {e}\n")
        return 1

    # Evaluate match
    result = evaluate_job(profile, jd_text)

    # Optional role override handling
    if args.role and args.role.strip():
        logger.debug(f"Role override requested: {args.role}")

    if args.json:
        out_dict = result.to_dict()
        if fetched.title:
            out_dict["extracted_title"] = fetched.title
        if fetched.company:
            out_dict["extracted_company"] = fetched.company
        if fetched.url:
            out_dict["source_url"] = fetched.url
        print(json.dumps(out_dict, indent=2))
        return 0

    # Human-readable formatted output
    bd = result.breakdown
    print("\n" + "=" * 72)
    print("CAREER AUTOMATION: JOB SUITABILITY EVALUATION")
    print("=" * 72)
    if fetched.title:
        print(f"Posting Title:     {fetched.title}")
    if fetched.company:
        print(f"Organization:      {fetched.company}")
    if fetched.url:
        print(f"Source URL:        {fetched.url}")
    print(f"Target Role Lens:  {result.target_role}")
    print(f"Overall Fit Score: {result.overall_score:.1f}%")
    print(f"Recommendation:    {result.rationale}")
    print("-" * 72)
    print("Dimension Breakdown:")
    print(f"  - Skills Match (35%):     {bd.get('skills', 0.0):.1f}%")
    print(f"  - Title Alignment (25%):  {bd.get('title', 0.0):.1f}%")
    print(f"  - KPI Metrics (15%):      {bd.get('metrics', 0.0):.1f}%")
    print(f"  - Mobility Match (15%):   {bd.get('mobility', 0.0):.1f}%")
    print(f"  - Certifications (10%):   {bd.get('certs', 0.0):.1f}%")
    print("-" * 72)
    if result.matched_skills:
        print(f"Matched Skills ({len(result.matched_skills)}): {', '.join(result.matched_skills[:12])}")
    if result.missing_skills:
        print(f"Skill Gaps ({len(result.missing_skills)}):     {', '.join(result.missing_skills[:8])}")
    print("=" * 72 + "\n")
    return 0


def handle_tailor(args: argparse.Namespace) -> int:
    """Executes the 'tailor' subcommand."""
    if args.file and not Path(args.file).is_file():
        sys.stderr.write(f"Error: Job description file does not exist: {args.file}\n")
        return 1

    fetched, err = _resolve_fetched_job(
        direct_text=args.text,
        file_path=args.file,
        fallback_arg=args.jd,
        url=getattr(args, "url", None),
        from_clipboard=getattr(args, "paste", False),
    )
    if err == "FILE_NOT_FOUND":
        sys.stderr.write("Error: Could not read specified job description file.\n")
        return 1

    if not fetched or not fetched.text.strip():
        sys.stderr.write("Error: No job description provided. Specify --jd, --file, --text, --url, or --paste.\n")
        return 1

    jd_text = fetched.text

    # Load candidate profile
    try:
        profile = load_profile(args.profile)
    except Exception as e:
        sys.stderr.write(f"Error loading candidate profile: {e}\n")
        return 1

    # Resolve output directory with automatic recursive creation
    active_settings = get_settings()
    out_dir_path = Path(args.output_dir) if args.output_dir else (active_settings.output_dir / "tailored")
    out_dir_path.mkdir(parents=True, exist_ok=True)

    role_lens = args.role or fetched.title or "DevOps Engineer"
    company_name = args.company or fetched.company or ""
    fmt = (args.format or "md").lower().lstrip(".")

    try:
        if fmt == "pdf":
            cv_pdf_bytes = generate_cv_pdf(profile, job_text=jd_text, target_role=role_lens)
            letter_pdf_bytes = generate_cover_letter_pdf(
                profile,
                job_text=jd_text,
                target_role=role_lens,
                company_name=company_name,
            )
            cv_filename = get_cv_filename(profile, target_role=role_lens, output_format="pdf", company_name=company_name)
            letter_filename = get_letter_filename(profile, target_role=role_lens, output_format="pdf", company_name=company_name)
            cv_path = out_dir_path / cv_filename
            letter_path = out_dir_path / letter_filename
            cv_path.write_bytes(cv_pdf_bytes)
            letter_path.write_bytes(letter_pdf_bytes)
            cv_pdf_path = cv_path
            letter_pdf_path = letter_path
        else:
            cv_content = generate_cv(profile, job_text=jd_text, target_role=role_lens, output_format=fmt)
            letter_content = generate_cover_letter(
                profile,
                job_text=jd_text,
                target_role=role_lens,
                company_name=company_name,
                output_format=fmt,
            )
            cv_filename = get_cv_filename(profile, target_role=role_lens, output_format=fmt)
            letter_filename = safe_filename(
                profile.candidate.first_name,
                profile.candidate.last_name,
                role_lens,
                "Cover_Letter",
                fmt,
            )
            cv_path = out_dir_path / cv_filename
            letter_path = out_dir_path / letter_filename
            cv_path.write_text(cv_content, encoding="utf-8")
            letter_path.write_text(letter_content, encoding="utf-8")

            # Always generate companion PDF files so every tailored job has ready-to-send PDFs
            cv_pdf_bytes = generate_cv_pdf(profile, job_text=jd_text, target_role=role_lens)
            letter_pdf_bytes = generate_cover_letter_pdf(
                profile,
                job_text=jd_text,
                target_role=role_lens,
                company_name=company_name,
            )
            cv_pdf_path = out_dir_path / get_cv_filename(profile, target_role=role_lens, output_format="pdf", company_name=company_name)
            letter_pdf_path = out_dir_path / get_letter_filename(profile, target_role=role_lens, output_format="pdf", company_name=company_name)
            cv_pdf_path.write_bytes(cv_pdf_bytes)
            letter_pdf_path.write_bytes(letter_pdf_bytes)
    except Exception as e:
        sys.stderr.write(f"Error generating tailored materials: {e}\n")
        return 1

    print("\n" + "=" * 72)
    print("CAREER AUTOMATION: TAILORED APPLICATION PACKAGE GENERATED")
    print("=" * 72)
    print(f"Target Role:        {role_lens}")
    print(f"Target Company:     {company_name or 'General Application'}")
    print(f"Primary Format:     {fmt.upper()}")
    print(f"Tailored CV:        {cv_path.resolve()}")
    print(f"Tailored Letter:    {letter_path.resolve()}")
    print(f"PDF CV:             {cv_pdf_path.resolve()}")
    print(f"PDF Cover Letter:   {letter_pdf_path.resolve()}")
    print("=" * 72 + "\n")
    return 0


def handle_apply(args: argparse.Namespace) -> int:
    """
    Executes the 'apply' subcommand:
    1. Ingests job from --url, --paste, --file, --text, --jd, or data/paste_job_here.txt.
    2. Evaluates fit against Single Source of Truth.
    3. Generates opportunity-specific PDF CV and PDF Cover Letter (plus MD/HTML).
    4. Outputs succinct application instructions and optionally emails the PDF package.
    """
    if args.file and not Path(args.file).is_file():
        sys.stderr.write(f"Error: Job description file does not exist: {args.file}\n")
        return 1

    fetched, err = _resolve_fetched_job(
        direct_text=args.text,
        file_path=args.file,
        fallback_arg=args.jd,
        url=args.url,
        from_clipboard=args.paste,
        check_dropzone=True,
    )
    if err == "FILE_NOT_FOUND":
        sys.stderr.write("Error: Specified job description file could not be read.\n")
        return 1

    if not fetched or not fetched.text.strip():
        sys.stderr.write(
            "Error: No job description found. Pass --url, --paste, --file, --text, "
            "or paste the job description into data/paste_job_here.txt.\n"
        )
        return 1

    try:
        profile = load_profile(args.profile)
    except Exception as e:
        sys.stderr.write(f"Error loading candidate profile: {e}\n")
        return 1

    jd_text = fetched.text
    eval_res = evaluate_job(profile, jd_text)

    role_title = args.role or fetched.title or eval_res.target_role or "Cloud & DevOps Engineer"
    company_name = args.company or fetched.company or "Hiring Organization"

    active_settings = get_settings()
    out_dir_path = Path(args.output_dir) if args.output_dir else (active_settings.output_dir / "applications")
    out_dir_path.mkdir(parents=True, exist_ok=True)

    # Generate PDF CV & PDF Cover Letter (and companion MD/HTML)
    try:
        from tailoring.opportunity_storage import store_opportunity_package

        cv_pdf_bytes = generate_cv_pdf(profile, job_text=jd_text, target_role=role_title)
        letter_pdf_bytes = generate_cover_letter_pdf(
            profile,
            job_text=jd_text,
            target_role=role_title,
            company_name=company_name,
        )
        cv_md = generate_cv(profile, job_text=jd_text, target_role=role_title, output_format="md")
        letter_md = generate_cover_letter(
            profile,
            job_text=jd_text,
            target_role=role_title,
            company_name=company_name,
            output_format="md",
        )
        cv_docx = render_markdown_to_docx_bytes(cv_md)
        letter_docx = render_markdown_to_docx_bytes(letter_md)
        try:
            cv_html = generate_cv(profile, job_text=jd_text, target_role=role_title, output_format="html")
            letter_html = generate_cover_letter(
                profile,
                job_text=jd_text,
                target_role=role_title,
                company_name=company_name,
                output_format="html",
            )
        except Exception:
            cv_html = ""
            letter_html = ""

        cv_pdf_name = application_filename(profile, company_name, "CV")
        letter_pdf_name = application_filename(profile, company_name, "Cover Letter")
        cv_docx_name = application_filename(profile, company_name, "CV", "docx")
        letter_docx_name = application_filename(profile, company_name, "Cover Letter", "docx")
        cv_md_name = application_filename(profile, company_name, "CV", "md")
        letter_md_name = application_filename(profile, company_name, "Cover Letter", "md")

        # Store in dedicated opportunity folder with deduplication check
        eval_dict = {
            "overall_score": eval_res.overall_score,
            "rationale": eval_res.rationale,
            "breakdown": eval_res.breakdown,
            "matched_skills": eval_res.matched_skills,
            "missing_skills": eval_res.missing_skills,
        }
        pkg_res = store_opportunity_package(
            base_dir=out_dir_path,
            company=company_name,
            role_title=role_title,
            jd_text=jd_text,
            cv_pdf_bytes=cv_pdf_bytes,
            letter_pdf_bytes=letter_pdf_bytes,
            cv_md_text=cv_md,
            letter_md_text=letter_md,
            cv_html_text=cv_html,
            letter_html_text=letter_html,
            cv_pdf_filename=cv_pdf_name,
            letter_pdf_filename=letter_pdf_name,
            eval_summary=eval_dict,
            source_url=fetched.url or "",
            location=fetched.location or "",
            check_deduplication=True,
            cv_docx_bytes=cv_docx,
            letter_docx_bytes=letter_docx,
            cv_docx_filename=cv_docx_name,
            letter_docx_filename=letter_docx_name,
        )

        is_reused = bool(pkg_res.get("reused"))
        reused_reason = pkg_res.get("match_reason", "")
        opp_folder = pkg_res["folder_path"]
        cv_pdf_path = pkg_res.get("cv_pdf_path") or (opp_folder / cv_pdf_name)
        letter_pdf_path = pkg_res.get("letter_pdf_path") or (opp_folder / letter_pdf_name)
        cv_md_path = opp_folder / cv_md_name
        letter_md_path = opp_folder / letter_md_name
        cv_docx_path = pkg_res.get("cv_docx_path") or (opp_folder / cv_docx_name)
        letter_docx_path = pkg_res.get("letter_docx_path") or (opp_folder / letter_docx_name)

        # If caller specified a custom output_dir, ensure root copy also exists for test compatibility
        if args.output_dir:
            direct_cv = Path(args.output_dir) / cv_pdf_name
            direct_letter = Path(args.output_dir) / letter_pdf_name
            if not direct_cv.is_file():
                direct_cv.write_bytes(cv_pdf_bytes)
            if not direct_letter.is_file():
                direct_letter.write_bytes(letter_pdf_bytes)
    except Exception as e:
        sys.stderr.write(f"Error generating PDF application package: {e}\n")
        return 1

    email_dispatched = False
    email_result_path = ""
    if args.email:
        try:
            from dispatch.digest import build_digest_email
            from dispatch.mailer import send_email

            opp_payload = {
                "title": role_title,
                "company": company_name,
                "location": fetched.location or "Remote / Nigeria Eligible",
                "url": fetched.url or "",
                "overall_score": eval_res.overall_score,
                "rationale": eval_res.rationale,
                "matched_skills": eval_res.matched_skills,
                "missing_skills": eval_res.missing_skills,
                "attached_cv_filename": cv_pdf_name,
                "attached_letter_filename": letter_pdf_name,
            }
            subject = f"Daily Career Application Package: {role_title} at {company_name} ({eval_res.overall_score:.1f}% Fit)"
            msg = build_digest_email(
                opportunities=[opp_payload],
                candidate=profile,
                recipient=active_settings.notification_email,
                subject=subject,
                attachments=[
                    (cv_pdf_name, cv_pdf_bytes),
                    (letter_pdf_name, letter_pdf_bytes),
                    (cv_docx_name, cv_docx),
                    (letter_docx_name, letter_docx),
                ],
            )
            email_result_path = send_email(
                msg,
                dry_run=(not args.live),
                output_dir=out_dir_path,
            )
            email_dispatched = bool(email_result_path)
        except Exception as e:
            sys.stderr.write(f"Error sending application package email: {e}\n")
            return 1

    summary = {
        "source_type": fetched.source_type,
        "source_url": fetched.url,
        "role_title": role_title,
        "company_name": company_name,
        "location": fetched.location,
        "overall_score": eval_res.overall_score,
        "rationale": eval_res.rationale,
        "breakdown": eval_res.breakdown,
        "matched_skills": eval_res.matched_skills,
        "missing_skills": eval_res.missing_skills,
        "opportunity_directory": str(opp_folder.resolve()),
        "reused_existing": is_reused,
        "cv_pdf_path": str(cv_pdf_path.resolve()),
        "letter_pdf_path": str(letter_pdf_path.resolve()),
        "cv_md_path": str(cv_md_path.resolve()),
        "letter_md_path": str(letter_md_path.resolve()),
        "cv_docx_path": str(cv_docx_path.resolve()),
        "letter_docx_path": str(letter_docx_path.resolve()),
        "email_dispatched": email_dispatched,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    print("\n" + "=" * 76)
    print("CAREER AUTOMATION: ONE-STEP JOB EVALUATION & PDF APPLICATION PACKAGE")
    print("=" * 76)
    print(f"Ingestion Channel:  {fetched.source_type}")
    if fetched.url:
        print(f"Job Posting URL:    {fetched.url}")
    print(f"Target Role:        {role_title}")
    print(f"Organization:       {company_name}")
    print(f"Overall Fit Score:  {eval_res.overall_score:.1f}% ({eval_res.rationale})")
    if is_reused:
        print("-" * 76)
        print(f"[REUSED EXISTING PACKAGE] Closely matches existing opportunity: {opp_folder.name}")
        print(f"  Similarity Match Reason: {reused_reason}")
        print("  Reusing already tailored, verified documents (preventing duplicate files).")
    else:
        print(f"Dedicated Folder:   {opp_folder.resolve()}")
    print("-" * 76)
    print("Opportunity Application Files:")
    print(f"  [1] Dedicated Dir:    {opp_folder.resolve()}")
    print(f"  [2] PDF CV:           {cv_pdf_path.resolve()}")
    print(f"  [3] PDF Cover Letter: {letter_pdf_path.resolve()}")
    print(f"  [4] Markdown CV:      {cv_md_path.resolve()}")
    print(f"  [5] Markdown Letter:  {letter_md_path.resolve()}")
    print("-" * 76)
    print("Succinct Application Instructions:")
    print(f"  1. Open Portal:  {fetched.url or 'Open the employer application portal'}")
    print(f"  2. Upload CV:    Attach '{cv_pdf_name}'")
    print(f"  3. Upload Letter:Attach '{letter_pdf_name}'")
    matched_skills = ", ".join(eval_res.matched_skills[:5]) or "No profile-listed skills matched"
    print(f"  4. Key Profile Facts: Highlight only profile-listed skills relevant to the position: {matched_skills}.")
    if args.email:
        mode_str = "LIVE SMTP" if args.live else "DRY-RUN"
        print(f"  5. Email Status: Dispatched ({mode_str}) to {active_settings.recipient_email}: {email_dispatched}")
    print("=" * 76 + "\n")
    return 0


def handle_digest(args: argparse.Namespace) -> int:
    """Executes the 'digest' subcommand."""
    try:
        from scheduler.daily_dispatch import run_daily_job
    except ImportError as e:
        sys.stderr.write(f"Error importing scheduler module: {e}\n")
        return 1

    dry_run = False if args.live else True
    try:
        res = run_daily_job(
            dry_run=dry_run,
            date_str=args.date,
            output_dir=args.output_dir,
            force=args.force,
            per_opportunity_email=getattr(args, "per_opportunity", False),
        )
        print(json.dumps(res, indent=2))
        return 0
    except Exception as e:
        sys.stderr.write(f"Digest execution failed: {e}\n")
        return 1


def handle_audit(args: argparse.Namespace) -> int:
    """Executes the 'audit' subcommand for Daily Workflow Self-Review & Optimization."""
    try:
        from scheduler.workflow_optimizer import format_audit_markdown, run_workflow_audit
    except ImportError as e:
        sys.stderr.write(f"Error importing workflow optimizer: {e}\n")
        return 1

    try:
        profile = load_profile()
        out_dir = Path(args.output_dir) if args.output_dir else None
        report = run_workflow_audit(profile=profile, output_dir=out_dir)
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(format_audit_markdown(report))
        return 0
    except Exception as e:
        sys.stderr.write(f"Workflow audit failed: {e}\n")
        return 1


def handle_feedback(args: argparse.Namespace) -> int:
    """Records explicit candidate feedback without changing profile data."""
    active_settings = get_settings()
    state_file = (
        Path(args.state_file)
        if args.state_file
        else active_settings.output_dir / "state" / "role_feedback.json"
    )
    try:
        data = record_role_feedback(state_file, args.role, args.outcome)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"Error recording candidate feedback: {exc}\n")
        return 1

    print(json.dumps({
        "role": args.role,
        "outcome": args.outcome,
        "recorded_counts": data["roles"][args.role],
        "state_file": str(state_file.resolve()),
    }, indent=2))
    return 0


def handle_stepcon(args: argparse.Namespace) -> int:
    """Executes the 'stepcon' subcommand."""
    if args.file and not Path(args.file).is_file():
        sys.stderr.write(f"Error: Tender description file does not exist: {args.file}\n")
        return 1

    try:
        from consultancy.tenders import evaluate_tender, fetch_tenders
        from consultancy.proposals import generate_proposal, get_proposal_filename
    except ImportError as e:
        sys.stderr.write(f"Error importing consultancy module: {e}\n")
        return 1

    try:
        profile = load_profile()
        stepcon = profile.stepcon_solutions
    except Exception as e:
        sys.stderr.write(f"Error loading Stepcon profile: {e}\n")
        return 1

    # Mode 1: Discover tenders
    if args.discover:
        tenders = fetch_tenders(dry_run=args.dry_run)
        if args.json:
            print(json.dumps([t.to_dict() for t in tenders], indent=2))
            return 0
        print("\n" + "=" * 72)
        print("STEPCON SOLUTIONS (RC - 8284984): DISCOVERED TENDERS")
        print("=" * 72)
        for idx, t in enumerate(tenders, 1):
            eval_res = evaluate_tender(stepcon, t.description)
            print(f"#{idx}. [{t.id}] {t.title}")
            print(f"    Client: {t.client or 'Open Tender'} | Budget: {t.budget}")
            print(f"    Fit Score: {eval_res.overall_score:.1f}% ({eval_res.rationale})")
            print("-" * 72)
        print("=" * 72 + "\n")
        return 0

    # Mode 2: Proposal generation
    if args.proposal:
        tender_text = _resolve_input_text(None, None, fallback_arg=args.proposal)
        if not tender_text:
            sys.stderr.write("Error: No tender description provided for proposal generation.\n")
            return 1

        tender_data = {
            "title": "Enterprise Cloud & DevSecOps Modernization",
            "client": args.client or "Enterprise Client",
            "description": tender_text,
        }
        proposal_text = generate_proposal(stepcon, tender_data, candidate=profile)

        if args.output_dir:
            out_dir = Path(args.output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            prop_filename = get_proposal_filename(tender_data)
            prop_path = out_dir / prop_filename
            prop_path.write_text(proposal_text, encoding="utf-8")
            print(f"Proposal written to: {prop_path.resolve()}")
        else:
            print(proposal_text)
        return 0

    # Mode 3: Evaluate tender
    tender_input = _resolve_input_text(args.text, args.file, fallback_arg=args.eval)
    if args.file and tender_input is None:
        sys.stderr.write(f"Error: Could not read specified tender file: {args.file}\n")
        return 1

    if args.eval is not None or args.text is not None or args.file is not None:
        if not tender_input or not str(tender_input).strip():
            sys.stderr.write("Error: No tender description provided. Specify --text, --file, or --eval.\n")
            return 1

    if tender_input and str(tender_input).strip():
        res = evaluate_tender(stepcon, tender_input)
        if args.json:
            print(json.dumps(res.to_dict(), indent=2))
            return 0

        print("\n" + "=" * 72)
        print("STEPCON SOLUTIONS (RC - 8284984): TENDER EVALUATION")
        print("=" * 72)
        print(f"Overall Fit Score: {res.overall_score:.1f}%")
        print(f"Recommendation:    {res.rationale}")
        print("-" * 72)
        bd = res.breakdown
        print(f"  - Offerings Match (40%):  {bd.get('offerings', 0.0):.1f}%")
        print(f"  - SLA Alignment (25%):    {bd.get('sla', 0.0):.1f}%")
        print(f"  - Commercial Model (20%): {bd.get('commercial', 0.0):.1f}%")
        print(f"  - Credentials Match (15%):{bd.get('credentials', 0.0):.1f}%")
        print("=" * 72 + "\n")
        return 0

    # Default fallback: show tenders
    tenders = fetch_tenders(dry_run=True)
    print(f"Stepcon Solutions (RC - 8284984) pipeline active. {len(tenders)} tenders available. Use --help for options.")
    return 0


# ============================================================================
# 3. Dedicated Stdin Evaluation Interface
# ============================================================================

def evaluate_from_stdin(text: str) -> int:
    """
    Evaluates candidate suitability directly from a standard input text string.
    Explicitly contracted by e2e_tests/test_tier2_boundaries.py (test_f13_b2_empty_stdin_input).
    """
    if text is None or not str(text).strip():
        sys.stderr.write("Error: evaluate_from_stdin received empty or whitespace input.\n")
        return 1

    try:
        profile = load_profile()
        res = evaluate_job(profile, str(text).strip())
        print(f"Evaluated Match Score: {res.overall_score:.1f}% | {res.rationale}")
        return 0
    except Exception as e:
        sys.stderr.write(f"Error during stdin evaluation: {e}\n")
        return 1


def handle_discover(args: argparse.Namespace) -> int:
    """
    Executes the 'discover' subcommand: role-title-driven cross-company ATS search
    with sequential or seeded-random company rotation and zero company names required.
    """
    from discovery.ats_providers import run_multi_ats_discovery
    from discovery.board_registry import (
        BoardRegistry,
        DEFAULT_REGISTRY_PATH,
        SUPPORTED_ATS_PROVIDERS,
    )
    from discovery.filters import filter_opportunities
    from discovery.sources import (
        COMPANY_BOARD_CATALOG_PATH,
        extract_profile_target_roles,
        fetch_opportunities,
    )
    from discovery.verifier import verify_opportunities
    from scheduler.opportunity_history import filter_new_opportunities

    try:
        profile = load_profile(args.profile, allow_fallback=True)
    except Exception as e:
        sys.stderr.write(f"Error loading candidate profile: {e}\n")
        return 1

    custom_roles = bool(args.role)
    target_roles = [r.strip() for r in (args.role or []) if r and r.strip()]
    if not target_roles:
        target_roles = extract_profile_target_roles(profile)

    providers = [
        p.strip().casefold()
        for p in str(args.ats or "").split(",")
        if p.strip().casefold() in SUPPORTED_ATS_PROVIDERS
    ]
    if not providers:
        sys.stderr.write(
            f"Error: No valid ATS providers specified. Choose from: {', '.join(SUPPORTED_ATS_PROVIDERS)}\n"
        )
        return 1

    is_live = bool(args.live) and not bool(args.dry_run)
    reg_path = Path(args.registry_path) if args.registry_path else DEFAULT_REGISTRY_PATH
    boards_per_ats = max(1, int(args.boards or 40))

    if not is_live:
        # Offline dry-run: preview planned batches from local registry + synthetic sample matches
        reg = BoardRegistry.load(reg_path)
        reg.bootstrap_curated(curated_path=COMPANY_BOARD_CATALOG_PATH)
        preview_telemetry: Dict[str, Dict[str, Any]] = {}
        for prov in providers:
            batch = reg.select_batch(prov, batch_size=boards_per_ats, mode=args.mode, seed=args.seed)
            summary = reg.provider_summary(prov)
            preview_telemetry[prov] = {
                "provider": prov,
                "mode": args.mode,
                "catalog_total": summary["total"],
                "planned": len(batch),
                "scanned": 0,
                "live_200": 0,
                "empty_200": 0,
                "failed_404": 0,
                "rate_limited": 0,
                "errors": 0,
                "title_matched": 0,
                "eligible": 0,
                "stopped_reason": "dry_run_preview",
                "sample_boards": [b["slug"] for b in batch[:5]],
            }
        synth = fetch_opportunities(query_roles=target_roles, dry_run=True, offline_mode=True, limit=args.limit)
        eligible = filter_opportunities(synth, candidate=profile)
        ranked = []
        for opp in eligible:
            text = f"{opp.title} | {opp.location}\n\n{opp.description}"
            score_res = evaluate_job(profile, text)
            ranked.append((opp, score_res))
        ranked.sort(key=lambda x: x[1].overall_score, reverse=True)
        top_items = ranked[: args.limit]
        payload = {
            "mode": "dry_run",
            "rotation_mode": args.mode,
            "query_roles": target_roles,
            "providers": providers,
            "telemetry": preview_telemetry,
            "opportunities_count": len(top_items),
            "opportunities": [
                {
                    "title": o.title,
                    "company": o.company,
                    "source": o.source,
                    "location": o.location,
                    "url": o.url,
                    "posted_date": o.posted_date,
                    "fit_score": round(r.overall_score, 1),
                    "target_role": r.target_role,
                }
                for o, r in top_items
            ],
        }
        if args.json:
            print(json.dumps(payload, indent=2))
            return 0
        print("\n" + "=" * 88)
        print(f"CROSS-COMPANY ATS DISCOVERY [DRY-RUN PREVIEW | mode={args.mode}]")
        print("=" * 88)
        print(f"Target Roles ({len(target_roles)}): {', '.join(target_roles[:6])}{' ...' if len(target_roles) > 6 else ''}")
        print("-" * 88)
        print(f"{'ATS Provider':<18} {'Catalog':>8} {'Planned':>8} {'Sample Boards (next due)'}")
        for prov, tel in preview_telemetry.items():
            sample = ", ".join(tel["sample_boards"]) or "(will sync on --live)"
            print(f"{prov:<18} {tel['catalog_total']:>8} {tel['planned']:>8}  {sample}")
        print("-" * 88)
        print(f"Offline Synthetic Matches: {len(top_items)} eligible posting(s). Re-run with --live to query real ATS boards.")
        print("=" * 88 + "\n")
        return 0

    # Live multi-ATS discovery (no email sent)
    save_state = not bool(args.no_save_state)
    opps, telemetry = run_multi_ats_discovery(
        providers=providers,
        registry_path=reg_path,
        curated_path=COMPANY_BOARD_CATALOG_PATH,
        query_roles=target_roles,
        boards_per_provider=boards_per_ats,
        mode=args.mode,
        seed=args.seed,
        save_state=save_state,
        sync_catalog=True,
        force_sync=bool(args.sync_catalog),
        limit=max(2000, args.limit * 20),
    )
    eligible = filter_opportunities(opps, candidate=profile)
    suppressed = 0
    if args.new_only:
        history_path = get_settings().output_dir / "state" / "opportunity_history.json"
        eligible, suppressed = filter_new_opportunities(eligible, history_path)
    if args.verify_links and eligible:
        eligible = [o for o in verify_opportunities(eligible, offline_mode=False) if getattr(o, "is_active", True)]

    ranked = []
    for opp in eligible:
        text = f"{opp.title} | {opp.location}\n\n{opp.description}" if opp.description else f"{opp.title} | {opp.location}"
        score_res = evaluate_job(profile, text)
        # Preserve all eligible matches when user supplied custom --role titles
        if custom_roles or score_res.overall_score > 0:
            ranked.append((opp, score_res))
    ranked.sort(key=lambda x: x[1].overall_score, reverse=True)
    top_items = ranked[: args.limit]

    payload = {
        "mode": "live",
        "rotation_mode": args.mode,
        "query_roles": target_roles,
        "providers": providers,
        "state_saved": save_state,
        "telemetry": telemetry,
        "title_matched_total": len(opps),
        "eligible_total": len(eligible),
        "suppressed_previously_sent": suppressed,
        "opportunities_count": len(top_items),
        "opportunities": [
            {
                "title": o.title,
                "company": o.company,
                "source": o.source,
                "location": o.location,
                "url": o.url,
                "posted_date": o.posted_date,
                "fit_score": round(r.overall_score, 1),
                "target_role": r.target_role,
            }
            for o, r in top_items
        ],
    }

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print("\n" + "=" * 96)
    print(f"CROSS-COMPANY ATS DISCOVERY [LIVE | mode={args.mode} | boards/ATS={boards_per_ats} | email=OFF]")
    print("=" * 96)
    print(f"Target Roles ({len(target_roles)}): {', '.join(target_roles[:6])}{' ...' if len(target_roles) > 6 else ''}")
    print("-" * 96)
    print(
        f"{'ATS':<16} {'Catalog':>8} {'Scanned':>8} {'Live200':>8} {'Empty':>6} "
        f"{'404/Err':>8} {'429':>4} {'Matched':>8} {'Elig':>6} {'Sec':>6} {'Status'}"
    )
    for prov, tel in telemetry.items():
        errs = int(tel.get("failed_404", 0)) + int(tel.get("errors", 0))
        print(
            f"{prov:<16} {tel.get('catalog_total', 0):>8} {tel.get('scanned', 0):>8} "
            f"{tel.get('live_200', 0):>8} {tel.get('empty_200', 0):>6} {errs:>8} "
            f"{tel.get('rate_limited', 0):>4} {tel.get('title_matched', 0):>8} "
            f"{tel.get('eligible', 0):>6} {tel.get('elapsed_sec', 0):>5.1f}s {tel.get('stopped_reason', 'ok')}"
        )
    print("-" * 96)
    print(f"Top Eligible Matches ({len(top_items)} of {len(eligible)} eligible / {len(opps)} title-matched):")
    for idx, (opp, res) in enumerate(top_items, 1):
        print(f"  {idx:>2}. [{res.overall_score:>5.1f}%] [{opp.source}] {opp.title} — {opp.company}")
        print(f"      Location: {opp.location or 'Not specified'} | Posted: {opp.posted_date or 'N/A'}")
        print(f"      URL:      {opp.url}")
    print("=" * 96 + "\n")
    return 0


def handle_rebuild(args: argparse.Namespace) -> int:
    """Executes the 'rebuild' (alias: 'render') subcommand."""
    from tailoring.rebuilder import rebuild_opportunity_package
    target = args.opportunity or args.file or "Gates_Foundation"
    from_fmt = getattr(args, "from_format", "md")

    try:
        res = rebuild_opportunity_package(target, from_format=from_fmt)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0

        print("\n" + "=" * 76)
        print("CAREER AUTOMATION: APPLICATION DOCUMENT REBUILD ENGINE")
        print("=" * 76)
        print(f"Opportunity Directory: {res['opportunity_directory']}")
        print(f"Source Format:         {from_fmt.upper()} -> PDF")
        print("-" * 76)
        print("Rebuilt Documents:")
        for doc in res["rebuilt_documents"]:
            print(f"  [{doc['type']}] Source: {doc['source']} -> PDF: {doc['pdf']} ({doc['pages']} pages) [{doc['status'].upper()}]")
        print("=" * 76 + "\n")
        return 0
    except Exception as e:
        sys.stderr.write(f"Error rebuilding application documents: {e}\n")
        return 1


def handle_correct(args: argparse.Namespace) -> int:
    """Executes the 'correct' (alias: 'patch') subcommand."""
    from tailoring.rebuilder import patch_opportunity_text
    target = args.opportunity or "Gates_Foundation"
    find_str = args.find
    replace_str = args.replace

    if not find_str or replace_str is None:
        sys.stderr.write("Error: Both --find and --replace must be specified.\n")
        return 1

    try:
        res = patch_opportunity_text(target, find_str, replace_str)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0

        print("\n" + "=" * 76)
        print("CAREER AUTOMATION: FIND & REPLACE CORRECTION ENGINE")
        print("=" * 76)
        print(f"Opportunity Target: {res['folder']}")
        print(f"Find String:        '{find_str}'")
        print(f"Replacement:        '{replace_str}'")
        print(f"Patched Files ({len(res['modified_files'])}): {', '.join(res['modified_files']) if res['modified_files'] else 'None (string not present)'}")
        print("-" * 76)
        print("Recompiled Application Documents:")
        for doc in res["rebuilt"]:
            print(f"  [{doc['type']}] Source: {doc['source']} -> PDF: {doc['pdf']} ({doc['pages']} pages)")

        if getattr(args, "profile", False):
            p_path = find_profile_data_path()
            if p_path is None:
                raise FileNotFoundError("Candidate profile was not found; no source-of-truth data was changed.")
            p_txt = p_path.read_text(encoding="utf-8")
            if find_str in p_txt:
                p_path.write_text(p_txt.replace(find_str, replace_str), encoding="utf-8")
                print(f"  [Single Source of Truth Updated]: {p_path.name}")

        print("=" * 76 + "\n")
        return 0
    except Exception as e:
        sys.stderr.write(f"Error executing correction: {e}\n")
        return 1


def handle_learn(args: argparse.Namespace) -> int:
    """Executes `learn` subcommand: displays rolling Goal-vs-Actual & adaptive policy."""
    from scheduler.self_learning import (
        DEFAULT_LEARNING_STATE_PATH,
        get_adaptive_discovery_plan,
        load_learning_state,
        render_self_learning_markdown,
    )

    state_path = Path(args.state_file) if getattr(args, "state_file", None) else DEFAULT_LEARNING_STATE_PATH
    state = load_learning_state(state_path)
    runs = state.get("runs") or []
    next_plan = state.get("adaptive_policy") or get_adaptive_discovery_plan(state)

    if getattr(args, "json", False):
        print(json.dumps({
            "state_path": str(state_path),
            "runs_tracked": len(runs),
            "latest_goal_scorecard": (runs[-1].get("goal_scorecard") if runs else None),
            "adaptive_policy": next_plan,
            "provider_stats": state.get("provider_stats") or {},
            "skill_gap_days": state.get("skill_gap_days") or {},
        }, indent=2))
        return 0

    if not runs:
        print(f"No self-learning runs recorded yet at {state_path}.")
        print("Run `python -m scheduler.daily_dispatch --live` (or `--dry-run`) to start collecting multi-day telemetry.")
        return 0

    latest = runs[-1]
    scorecard = latest.get("goal_scorecard") or {}
    print(render_self_learning_markdown(state, scorecard, next_plan, latest))
    return 0


def handle_status(args: argparse.Namespace) -> int:
    """Executes `status` subcommand: unified Administrator Goal Matrix (G1..G8) + live run summary."""
    from scheduler.control_loop import build_admin_status

    active_settings = get_settings()
    state_dir = Path(args.state_dir) if getattr(args, "state_dir", None) else (active_settings.output_dir / "state")
    try:
        status_data = build_admin_status(project_root=PROJECT_ROOT, state_dir=state_dir)
    except Exception as exc:
        sys.stderr.write(f"Error building administrator status: {exc}\n")
        return 1

    if getattr(args, "json", False):
        print(json.dumps(status_data, indent=2))
        return 0

    summary = status_data.get("goal_summary") or {}
    learning = status_data.get("learning") or {}
    dispatch_info = status_data.get("dispatch") or {}
    fellowships_info = status_data.get("fellowships") or {}
    ci_guard = status_data.get("ci_guard") or {}

    print("\n" + "=" * 84)
    print(f"CAREER PLATFORM V{status_data.get('platform_version', '2.0')} — ADMINISTRATOR GOAL MATRIX & STATUS")
    print("=" * 84)
    print(
        f"Goals Summary:  {summary.get('implemented', 0)} Implemented | "
        f"{summary.get('partial', 0)} Partial | {summary.get('pending', 0)} Pending "
        f"(Total: {summary.get('total', 0)})"
    )
    print(
        f"CI Guard:       {'PASS' if ci_guard.get('passed') else 'FAIL'} "
        f"({ci_guard.get('checks_count', 0)} checks, {len(ci_guard.get('failures') or [])} failures)"
    )
    print("-" * 84)
    print(f"{'ID':<5} {'Status':<14} {'Goal'}")
    print("-" * 84)
    for goal in status_data.get("goals") or []:
        st = str(goal.get("status", "pending")).upper()
        print(f"{goal.get('id', ''):<5} [{st:<11}] {goal.get('title', '')}")
    print("-" * 84)
    print("Latest Live Run & Telemetry:")
    print(
        f"  Live Runs:    {learning.get('live_runs_count', 0)} "
        f"(Dry Runs Isolated: {learning.get('dry_runs_count', 0)})"
    )
    print(f"  Latest Live:  {learning.get('latest_live_date') or 'No live runs recorded yet'}")
    scorecard = learning.get("latest_goal_scorecard")
    if isinstance(scorecard, dict):
        print(
            f"  Last Score:   {scorecard.get('overall_score', 0.0)}/100 "
            f"(Grade {scorecard.get('grade', 'N/A')})"
        )
    print(
        f"  Dispatches:   {dispatch_info.get('total_dispatches', 0)} total "
        f"(Last: {dispatch_info.get('last_dispatch_date') or 'None'})"
    )
    print(f"  Fellowships:  {fellowships_info.get('tracked_alerts_count', 0)} milestone alert(s) tracked")
    policy = learning.get("adaptive_policy") or {}
    if policy.get("rotation_mode"):
        print(f"  ATS Policy:   mode={policy.get('rotation_mode')} | boards={policy.get('boards_by_provider') or 'default'}")
    if ci_guard.get("failures"):
        print("-" * 84)
        print("CI Guard Failures:")
        for fail in ci_guard["failures"]:
            print(f"  - {fail}")
    print("=" * 84 + "\n")
    return 0


def handle_check(args: argparse.Namespace) -> int:
    """Executes `check` subcommand: runs CI (and optional runtime) contract guards."""
    from scheduler.control_loop import run_ci_guard, validate_pre_dispatch_artifacts

    mode = getattr(args, "mode", "ci") or "ci"
    result = run_ci_guard(PROJECT_ROOT)
    checks = list(result.get("checks") or [])
    failures = list(result.get("failures") or [])

    if mode == "runtime":
        active_settings = get_settings()
        state_dir = Path(args.state_dir) if getattr(args, "state_dir", None) else (active_settings.output_dir / "state")
        runtime_issues: List[str] = []
        for fname in ("admin_status.json", "learning_state.json", "dispatch_log.json", "fellowship_history.json"):
            fpath = state_dir / fname
            if fpath.is_file():
                try:
                    json.loads(fpath.read_text(encoding="utf-8"))
                except Exception as exc:
                    runtime_issues.append(f"{fname}: invalid JSON ({exc})")
        if runtime_issues:
            detail = "; ".join(runtime_issues)
            checks.append({"name": "runtime_state_json_valid", "passed": False, "detail": detail})
            failures.append(f"[runtime_state_json_valid] {detail}")
        else:
            checks.append({"name": "runtime_state_json_valid", "passed": True, "detail": f"Verified state JSON integrity in {state_dir}."})

        pkg_root = state_dir.parent / "packages"
        if pkg_root.is_dir():
            dated_dirs = sorted((d for d in pkg_root.iterdir() if d.is_dir()), reverse=True)
            if dated_dirs:
                latest_dir = dated_dirs[0]
                pkg_files: List[Tuple[str, bytes]] = []
                for fpath in sorted(latest_dir.rglob("*")):
                    if fpath.is_file() and fpath.suffix.lower() in (".pdf", ".docx"):
                        pkg_files.append((fpath.name, fpath.read_bytes()))
                if pkg_files:
                    ok_pkg, pkg_errs = validate_pre_dispatch_artifacts(pkg_files, max_mb=50.0)
                    if ok_pkg:
                        checks.append({"name": "runtime_latest_packages_valid", "passed": True, "detail": f"Validated {len(pkg_files)} PDF/DOCX artifacts in {latest_dir.name}."})
                    else:
                        detail = "; ".join(pkg_errs)
                        checks.append({"name": "runtime_latest_packages_valid", "passed": False, "detail": detail})
                        failures.append(f"[runtime_latest_packages_valid] {detail}")

    passed = len(failures) == 0
    payload = {
        "mode": mode,
        "passed": passed,
        "checks": checks,
        "failures": failures,
    }

    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
        return 0 if passed else 1

    print("\n" + "=" * 78)
    print(f"CAREER PLATFORM V2 — CONTRACT GUARD CHECK (mode={mode.upper()})")
    print("=" * 78)
    for chk in checks:
        badge = "[PASS]" if chk["passed"] else "[FAIL]"
        print(f"  {badge} {chk['name']}: {chk['detail']}")
    print("-" * 78)
    print(f"Overall Result: {'PASSED' if passed else 'FAILED'} ({len(checks)} checks, {len(failures)} failures)")
    print("=" * 78 + "\n")
    return 0 if passed else 1


def handle_fellowships(args: argparse.Namespace) -> int:
    """Executes `fellowships` subcommand: discovers fellowships and optionally generates a packet."""
    from discovery.fellowships import (
        DEFAULT_FELLOWSHIP_HISTORY_PATH,
        DEFAULT_FELLOWSHIP_SOURCES_PATH,
        fetch_fellowships,
        generate_fellowship_packet,
    )

    sources_path = Path(args.sources) if getattr(args, "sources", None) else DEFAULT_FELLOWSHIP_SOURCES_PATH
    history_path = Path(args.history) if getattr(args, "history", None) else DEFAULT_FELLOWSHIP_HISTORY_PATH
    offline_mode = not bool(getattr(args, "live", False))

    try:
        res = fetch_fellowships(
            sources_path=sources_path,
            history_path=history_path,
            offline_mode=offline_mode,
        )
    except Exception as exc:
        sys.stderr.write(f"Error fetching fellowships: {exc}\n")
        return 1

    active = res.get("active") or []
    alerts = res.get("alerts") or []
    rejected = res.get("rejected") or []

    tailor_slug = getattr(args, "tailor", None)
    if tailor_slug:
        needle = str(tailor_slug).strip().lower()
        match = None
        for opp in active:
            if opp.slug.lower() == needle:
                match = opp
                break
        if match is None:
            for opp in active:
                if needle in opp.slug.lower() or needle in opp.title.lower() or needle in opp.organization.lower():
                    match = opp
                    break
        if match is None:
            avail = ", ".join(o.slug for o in active) or "(none)"
            sys.stderr.write(f"Error: No active fellowship matching '{tailor_slug}'. Available slugs: {avail}\n")
            return 1

        try:
            profile = load_profile(getattr(args, "profile", None))
        except Exception as exc:
            sys.stderr.write(f"Error loading candidate profile: {exc}\n")
            return 1

        active_settings = get_settings()
        if getattr(args, "output_dir", None):
            out_dir = Path(args.output_dir)
        else:
            folder_name = "_".join(part.capitalize() for part in match.slug.split("_") if part)
            out_dir = active_settings.output_dir / "applications" / folder_name

        try:
            pkt = generate_fellowship_packet(
                profile=profile,
                fellowship=match,
                output_dir=out_dir,
                use_llm=False,
            )
        except Exception as exc:
            sys.stderr.write(f"Error generating fellowship packet: {exc}\n")
            return 1

        if getattr(args, "json", False):
            print(json.dumps(pkt, indent=2))
            return 0 if pkt.get("fact_judge_passed") else 1

        print("\n" + "=" * 80)
        print(f"AI FELLOWSHIP PACKET GENERATED: {match.title} ({match.organization})")
        print("=" * 80)
        print(f"Slug:          {match.slug}")
        print(f"Output Dir:    {pkt['output_dir']}")
        print(f"Fact Judge:    {'PASSED' if pkt['fact_judge_passed'] else 'FAILED'}")
        print(f"Page Counts:   CV={pkt['pages']['cv']} page(s) | SOP={pkt['pages']['sop']} page(s)")
        print("-" * 80)
        for label, fpath in (pkt.get("files") or {}).items():
            print(f"  {label:<16} {fpath}")
        if pkt.get("errors"):
            print("-" * 80)
            for err in pkt["errors"]:
                print(f"  [ERROR] {err}")
        print("=" * 80 + "\n")
        return 0 if pkt.get("fact_judge_passed") else 1

    payload = {
        "mode": "live" if not offline_mode else "offline",
        "watchlist_checked": res.get("watchlist_checked", 0),
        "active_count": len(active),
        "alerts_count": len(alerts),
        "rejected_count": len(rejected),
        "active": [o.to_dict() for o in active],
        "alerts": [o.to_dict() for o in alerts],
        "sources_telemetry": res.get("sources_telemetry") or {},
    }

    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
        return 0

    print("\n" + "=" * 96)
    print(f"AI FELLOWSHIPS & PUBLIC-INTEREST GRANTS [{'LIVE' if not offline_mode else 'OFFLINE WATCHLIST'}]")
    print("=" * 96)
    print(
        f"Active Eligible: {len(active)} | New/Milestone Alerts: {len(alerts)} | "
        f"Watchlist Checked: {res.get('watchlist_checked', 0)} | Filtered Out: {len(rejected)}"
    )
    print("-" * 96)
    for idx, opp in enumerate(active, 1):
        due = f"{opp.days_remaining}d ({opp.deadline})" if opp.days_remaining is not None else (opp.deadline or "Rolling / Monitor")
        milestone = f" [{opp.alert_milestone.upper()} ALERT]" if opp.alert_milestone else ""
        print(f"  {idx:>2}. {opp.title} — {opp.organization}{milestone}")
        print(f"      Slug:        {opp.slug}")
        print(f"      Deadline:    {due} | Location: {opp.location}")
        print(f"      Eligibility: {opp.eligibility_reason}")
        print(f"      Portal URL:  {opp.apply_url or opp.url}")
    print("-" * 96)
    print("Tip: Generate a submission-ready CV + SOP + Portal Guide via:")
    print("     python cli/main.py fellowships --tailor <slug>")
    print("=" * 96 + "\n")
    return 0


# ============================================================================
# 4. Master CLI Runner
# ============================================================================

def run_cli(args: Optional[List[str]] = None) -> int:
    """
    Primary program entry point for executing CLI commands programmatically or via sys.argv.
    """
    parser = create_parser()

    if args is None:
        args = sys.argv[1:]

    if not args:
        parser.print_help()
        return 0

    try:
        parsed_args = parser.parse_args(args)
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        return 1

    if getattr(parsed_args, "verbose", False):
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s: %(message)s")
    else:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    subcmd = getattr(parsed_args, "subcommand", None)
    if subcmd == "eval":
        return handle_eval(parsed_args)
    elif subcmd == "tailor":
        return handle_tailor(parsed_args)
    elif subcmd == "apply":
        return handle_apply(parsed_args)
    elif subcmd == "discover":
        return handle_discover(parsed_args)
    elif subcmd == "digest":
        return handle_digest(parsed_args)
    elif subcmd == "audit":
        return handle_audit(parsed_args)
    elif subcmd == "learn":
        return handle_learn(parsed_args)
    elif subcmd == "status":
        return handle_status(parsed_args)
    elif subcmd == "check":
        return handle_check(parsed_args)
    elif subcmd == "fellowships":
        return handle_fellowships(parsed_args)
    elif subcmd == "feedback":
        return handle_feedback(parsed_args)
    elif subcmd == "stepcon":
        return handle_stepcon(parsed_args)
    elif subcmd in ("rebuild", "render"):
        return handle_rebuild(parsed_args)
    elif subcmd in ("correct", "patch"):
        return handle_correct(parsed_args)
    else:
        sys.stderr.write(f"Error: Unrecognized subcommand '{subcmd}'. Run --help for usage.\n")
        return 2


def main() -> int:
    """CLI script entry point."""
    return run_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
