"""
Unified Career Platform V2 Deterministic Control Loop (Learn -> Guard -> Review -> Score).
Module: scheduler.control_loop

Provides:
  - `load_goal_contract`: Loads and validates declarative `config/goal_contract.json` (G1..G8).
  - `run_ci_guard`: Deterministic CI contract checks across SSOT, ROLE_TAXONOMY parity,
    role templates, and generated CV/application artifacts.
  - `validate_pre_dispatch_artifacts`: Runtime pre-SMTP guard enforcing `%PDF`/`PK` magic
    bytes, attachment size limits, and zero forbidden tracker/mailto leaks.
  - `build_admin_status`: Aggregates honest administrator status across Goal Contract,
    live vs. dry-run learning state, dispatch logs, fellowships, and CI guard checks.
  - `render_daily_control_report`: Produces the single unified daily control report Markdown
    and `output/state/admin_status.json` snapshot.
"""

from __future__ import annotations

import datetime
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.competency import ROLE_TAXONOMY, classify_target_role
from ingestion.parser import load_profile_from_file
from scheduler.self_learning import load_learning_state
from tailoring.llm_tailor import verify_grounded_text

DEFAULT_GOAL_CONTRACT_PATH = Path("config/goal_contract.json")
VALID_GOAL_STATUSES = {"implemented", "partial", "pending"}

_FORBIDDEN_TRACKERS = ("credly.com", "youracclaim.com")
_FORBIDDEN_PLACEHOLDERS = ("[insert", "lorem ipsum", "{{", "}}")
_LIGATURE_GLITCH_RE = re.compile(r"[\u01af\u01b0\ufb00-\ufb06]")
_PURSUING_ONLY_FORBIDDEN_IN_CORE = (
    "wireshark",
    "tcpdump",
    "netflow",
    "mitre att&ck",
    "nist sp 800-61",
    "siem",
    "ids/ips",
)


def load_goal_contract(path: Path = DEFAULT_GOAL_CONTRACT_PATH) -> Dict[str, Any]:
    """Loads and validates the declarative G1..G8 goal contract JSON."""
    contract_path = Path(path)
    if not contract_path.is_file():
        raise FileNotFoundError(f"Goal contract not found at: {contract_path}")

    data = json.loads(contract_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Goal contract must be a JSON object with schema_version == 1.")

    goals = data.get("goals")
    if not isinstance(goals, list) or len(goals) != 8:
        raise ValueError(f"Goal contract must define exactly 8 goals (G1..G8); found {len(goals) if isinstance(goals, list) else 'invalid'}.")

    expected_ids = [f"G{i}" for i in range(1, 9)]
    seen_ids: List[str] = []
    for goal in goals:
        if not isinstance(goal, dict):
            raise ValueError("Each goal entry must be a JSON object.")
        gid = str(goal.get("id", ""))
        seen_ids.append(gid)
        status = str(goal.get("status", ""))
        if status not in VALID_GOAL_STATUSES:
            raise ValueError(f"Goal {gid} has invalid status '{status}' (expected one of {sorted(VALID_GOAL_STATUSES)}).")
        if not goal.get("title"):
            raise ValueError(f"Goal {gid} is missing a title.")
        if not isinstance(goal.get("owner_modules"), list) or not goal["owner_modules"]:
            raise ValueError(f"Goal {gid} must list non-empty owner_modules.")
        if not isinstance(goal.get("invariants"), list) or not goal["invariants"]:
            raise ValueError(f"Goal {gid} must list non-empty invariants.")
        if not isinstance(goal.get("thresholds"), dict):
            raise ValueError(f"Goal {gid} must define a thresholds object.")

    if seen_ids != expected_ids:
        raise ValueError(f"Goal IDs must be {expected_ids}, got {seen_ids}.")

    return data


def _extract_docx_xml_text(payload: bytes) -> Tuple[bool, str, str]:
    """Validates ZIP/PK structure of a .docx payload and extracts word/document.xml text."""
    if not payload.startswith(b"PK"):
        return False, "", "Missing PK ZIP header"
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return False, "", "Missing word/document.xml inside DOCX archive"
            xml_text = zf.read("word/document.xml").decode("utf-8", errors="replace")
            return True, xml_text, ""
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        return False, "", f"Corrupt DOCX archive: {exc}"


def validate_pre_dispatch_artifacts(
    attachments: Sequence[Tuple[str, bytes]],
    max_mb: float = 10.0,
) -> Tuple[bool, List[str]]:
    """
    Runtime pre-dispatch guard for email attachments.
    Enforces:
      - Total payload <= max_mb MB (default 10.0 MB SMTP ceiling)
      - Non-empty filenames and payloads
      - Valid `%PDF` magic bytes on `.pdf` files
      - Valid `PK` ZIP header + `word/document.xml` on `.docx` files with zero `(mailto:` / Credly leaks
      - Zero Credly/YourAcclaim links or placeholder markers in text/markdown/HTML payloads
    """
    errors: List[str] = []
    max_bytes = int(max_mb * 1024 * 1024)
    total_bytes = 0

    for filename, payload in attachments:
        fname = str(filename or "").strip()
        if not fname:
            errors.append("Attachment has an empty filename.")
            continue
        if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
            errors.append(f"Attachment '{fname}' has an empty payload.")
            continue

        raw_bytes = bytes(payload)
        total_bytes += len(raw_bytes)
        lower_name = fname.lower()

        if lower_name.endswith(".pdf"):
            if not raw_bytes.startswith(b"%PDF"):
                errors.append(f"PDF attachment '{fname}' is missing required %PDF magic bytes.")
        elif lower_name.endswith(".docx"):
            ok_docx, xml_text, err_msg = _extract_docx_xml_text(raw_bytes)
            if not ok_docx:
                errors.append(f"DOCX attachment '{fname}' failed validation: {err_msg}.")
            else:
                xml_lower = xml_text.lower()
                if "(mailto:" in xml_lower:
                    errors.append(f"DOCX attachment '{fname}' contains raw '(mailto:' leak.")
                for tracker in _FORBIDDEN_TRACKERS:
                    if tracker in xml_lower:
                        errors.append(f"DOCX attachment '{fname}' contains forbidden tracker '{tracker}'.")
                if _LIGATURE_GLITCH_RE.search(xml_text):
                    errors.append(f"DOCX attachment '{fname}' contains broken ligature glyphs.")
        elif lower_name.endswith((".md", ".txt", ".html", ".htm")):
            text = raw_bytes.decode("utf-8", errors="replace")
            text_lower = text.lower()
            for tracker in _FORBIDDEN_TRACKERS:
                if tracker in text_lower:
                    errors.append(f"Text attachment '{fname}' contains forbidden tracker '{tracker}'.")
            for ph in _FORBIDDEN_PLACEHOLDERS:
                if ph in text_lower:
                    errors.append(f"Text attachment '{fname}' contains unresolved placeholder '{ph}'.")
            if _LIGATURE_GLITCH_RE.search(text):
                errors.append(f"Text attachment '{fname}' contains broken ligature glyphs.")

    if total_bytes > max_bytes:
        actual_mb = total_bytes / (1024 * 1024)
        errors.append(
            f"Total attachment size {actual_mb:.2f} MB exceeds maximum allowed {max_mb:.2f} MB."
        )

    return len(errors) == 0, errors


def run_ci_guard(project_root: Path) -> Dict[str, Any]:
    """
    Runs deterministic CI contract checks across the repository:
      1. Declarative goal contract (`config/goal_contract.json`) validity.
      2. Candidate SSOT (`data/profile-data.json`) integrity & hygiene.
      3. `ROLE_TAXONOMY` <-> `targetTitles` parity.
      4. Role templates (`data/templates/roles/*.json`) SSOT compliance.
      5. Generated CV & application artifact hygiene (`assets/cv/`, `output/applications/`).
    """
    root = Path(project_root)
    checks: List[Dict[str, Any]] = []
    failures: List[str] = []

    def _record(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": passed, "detail": detail})
        if not passed:
            failures.append(f"[{name}] {detail}")

    # 1. Goal contract validation
    try:
        contract = load_goal_contract(root / DEFAULT_GOAL_CONTRACT_PATH)
        _record("goal_contract_valid", True, f"Loaded schema_version={contract['schema_version']} with 8 goals (G1..G8).")
    except Exception as exc:
        _record("goal_contract_valid", False, str(exc))

    # 2. Candidate SSOT profile validation
    profile = None
    profile_path = root / "data" / "profile-data.json"
    try:
        raw_text = profile_path.read_text(encoding="utf-8")
        raw_profile = json.loads(raw_text)
        profile = load_profile_from_file(profile_path, allow_fallback=False)

        ssot_issues: List[str] = []
        raw_lower = raw_text.lower()
        for tracker in _FORBIDDEN_TRACKERS:
            if tracker in raw_lower:
                ssot_issues.append(f"Forbidden tracker '{tracker}' found in profile-data.json")
        if profile.candidate.phone != "+2348130004114":
            ssot_issues.append(f"Unexpected phone '{profile.candidate.phone}' (expected '+2348130004114')")
        if profile.stepcon_solutions.cac_number != "RC - 8284984":
            ssot_issues.append(f"Unexpected Stepcon CAC '{profile.stepcon_solutions.cac_number}'")

        exp_map = {e.company: e.period for e in profile.experience}
        if exp_map.get("TeKnowledge") != "October 2021 – July 31, 2026":
            ssot_issues.append(f"Unexpected TeKnowledge period: '{exp_map.get('TeKnowledge')}'")
        if exp_map.get("GVOC") != "December 8, 2025 – Present":
            ssot_issues.append(f"Unexpected GVOC period: '{exp_map.get('GVOC')}'")

        if not raw_profile.get("projects"):
            ssot_issues.append("profile-data.json missing verified 'projects' list")
        if not raw_profile.get("pursuingSkills"):
            ssot_issues.append("profile-data.json missing 'pursuingSkills' list")

        core_skills_lower = " ".join(profile.get_skills_flat()).lower()
        for forbidden_core in _PURSUING_ONLY_FORBIDDEN_IN_CORE:
            if forbidden_core in core_skills_lower:
                ssot_issues.append(f"Pursuing-only skill '{forbidden_core}' leaked into core skillsMatrix")

        if ssot_issues:
            _record("profile_ssot_valid", False, "; ".join(ssot_issues))
        else:
            _record("profile_ssot_valid", True, f"Verified SSOT loaded with {len(profile.projects)} projects and separated pursuingSkills.")
    except Exception as exc:
        _record("profile_ssot_valid", False, f"Failed to load/validate profile-data.json: {exc}")

    # 3. ROLE_TAXONOMY <-> targetTitles parity
    if profile is not None:
        parity_issues: List[str] = []
        if len(ROLE_TAXONOMY) != 8:
            parity_issues.append(f"Expected 8 canonical roles in ROLE_TAXONOMY, found {len(ROLE_TAXONOMY)}")
        for cat_key, role_cat in profile.role_categories.items():
            for title in role_cat.target_titles:
                detected = classify_target_role(title)
                if detected not in ROLE_TAXONOMY:
                    parity_issues.append(f"targetTitle '{title}' mapped to unknown taxonomy role '{detected}'")
                lens = profile.get_role_lens(title)
                if lens.get("role_key") != cat_key:
                    parity_issues.append(
                        f"targetTitle '{title}' under '{cat_key}' resolved to mismatched lens '{lens.get('role_key')}'"
                    )
        if parity_issues:
            _record("role_taxonomy_parity", False, "; ".join(parity_issues))
        else:
            total_titles = sum(len(rc.target_titles) for rc in profile.role_categories.values())
            _record("role_taxonomy_parity", True, f"All {total_titles} commercial targetTitles map cleanly across 8 ROLE_TAXONOMY roles.")

    # 4. Role templates SSOT compliance (if directory exists)
    templates_dir = root / "data" / "templates" / "roles"
    if templates_dir.is_dir():
        template_issues: List[str] = []
        template_files = sorted(p for p in templates_dir.glob("*.json") if p.name != "manifest.json")
        for tf in template_files:
            try:
                tf_text = tf.read_text(encoding="utf-8")
                tf_lower = tf_text.lower()
                for tracker in _FORBIDDEN_TRACKERS:
                    if tracker in tf_lower:
                        template_issues.append(f"{tf.name}: forbidden tracker '{tracker}'")
                for ph in _FORBIDDEN_PLACEHOLDERS:
                    if ph in tf_lower:
                        template_issues.append(f"{tf.name}: unresolved placeholder '{ph}'")
                if "(mailto:" in tf_lower:
                    template_issues.append(f"{tf.name}: raw '(mailto:' leak")
                if _LIGATURE_GLITCH_RE.search(tf_text):
                    template_issues.append(f"{tf.name}: broken ligature glyph")
                data = json.loads(tf_text)
                if profile is not None and isinstance(data, dict) and data.get("summary"):
                    ok, errs = verify_grounded_text(str(data["summary"]), profile)
                    if not ok:
                        template_issues.append(f"{tf.name} summary failed Fact Judge: {'; '.join(errs)}")
            except Exception as exc:
                template_issues.append(f"{tf.name}: invalid JSON ({exc})")
        if template_issues:
            _record("role_templates_ssot_compliance", False, "; ".join(template_issues))
        else:
            _record("role_templates_ssot_compliance", True, f"Validated {len(template_files)} role template(s) cleanly.")
    else:
        _record("role_templates_ssot_compliance", True, "No data/templates/roles directory yet (skipped cleanly).")

    # 5. Generated CV & application artifact hygiene (`assets/cv/` + `output/applications/`)
    artifact_issues: List[str] = []
    scanned_count = 0
    for scan_dir in (root / "assets" / "cv", root / "output" / "applications"):
        if not scan_dir.is_dir():
            continue
        for file_path in sorted(scan_dir.rglob("*")):
            if not file_path.is_file():
                continue
            ext = file_path.suffix.lower()
            if ext not in (".pdf", ".docx", ".md"):
                continue
            scanned_count += 1
            rel = str(file_path.relative_to(root))
            raw = file_path.read_bytes()
            if not raw:
                artifact_issues.append(f"{rel}: empty file")
                continue
            if ext == ".pdf":
                if not raw.startswith(b"%PDF"):
                    artifact_issues.append(f"{rel}: missing %PDF header")
            elif ext == ".docx":
                ok_docx, xml_text, err_msg = _extract_docx_xml_text(raw)
                if not ok_docx:
                    artifact_issues.append(f"{rel}: {err_msg}")
                else:
                    xml_lower = xml_text.lower()
                    if "(mailto:" in xml_lower:
                        artifact_issues.append(f"{rel}: contains raw '(mailto:' leak")
                    for tracker in _FORBIDDEN_TRACKERS:
                        if tracker in xml_lower:
                            artifact_issues.append(f"{rel}: forbidden tracker '{tracker}'")
                    if _LIGATURE_GLITCH_RE.search(xml_text):
                        artifact_issues.append(f"{rel}: broken ligature glyph")
            elif ext == ".md":
                text = raw.decode("utf-8", errors="replace")
                text_lower = text.lower()
                for tracker in _FORBIDDEN_TRACKERS:
                    if tracker in text_lower:
                        artifact_issues.append(f"{rel}: forbidden tracker '{tracker}'")
                for ph in _FORBIDDEN_PLACEHOLDERS:
                    if ph in text_lower:
                        artifact_issues.append(f"{rel}: unresolved placeholder '{ph}'")
                if _LIGATURE_GLITCH_RE.search(text):
                    artifact_issues.append(f"{rel}: broken ligature glyph")

    if artifact_issues:
        _record("generated_artifacts_hygiene", False, "; ".join(artifact_issues))
    else:
        _record("generated_artifacts_hygiene", True, f"Scanned {scanned_count} generated artifact(s) with zero hygiene defects.")

    return {
        "passed": len(failures) == 0,
        "checks": checks,
        "failures": failures,
    }


def _safe_load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def build_admin_status(project_root: Path, state_dir: Path) -> Dict[str, Any]:
    """
    Aggregates a concise, honest administrator status snapshot from:
      - `config/goal_contract.json`
      - `state_dir/learning_state.json`
      - `state_dir/dispatch_log.json`
      - `state_dir/fellowship_history.json`
      - `run_ci_guard(project_root)`
    """
    root = Path(project_root)
    sdir = Path(state_dir)

    contract = load_goal_contract(root / DEFAULT_GOAL_CONTRACT_PATH)
    goals = contract.get("goals", [])
    status_counts = {"implemented": 0, "partial": 0, "pending": 0}
    for g in goals:
        st = g.get("status", "pending")
        if st in status_counts:
            status_counts[st] += 1

    learning_state = load_learning_state(sdir / "learning_state.json")
    live_runs = learning_state.get("live_runs") or []
    dry_runs = learning_state.get("dry_runs") or []
    latest_live = live_runs[-1] if live_runs else None

    skill_gap_days = learning_state.get("skill_gap_days") or {}
    top_skill_gaps = sorted(
        [
            {"skill": skill, "days": len(days)}
            for skill, days in skill_gap_days.items()
            if isinstance(days, list) and len(days) >= 2
        ],
        key=lambda x: x["days"],
        reverse=True,
    )[:8]

    dispatch_log = _safe_load_json(sdir / "dispatch_log.json")
    if isinstance(dispatch_log, dict):
        dispatches = dispatch_log.get("dispatches") or dispatch_log.get("dates") or []
        last_dispatch = dispatch_log.get("last_dispatch_date") or (dispatches[-1] if isinstance(dispatches, list) and dispatches else "")
        dispatch_info = {
            "last_dispatch_date": last_dispatch,
            "total_dispatches": len(dispatches) if isinstance(dispatches, list) else int(bool(last_dispatch)),
        }
    elif isinstance(dispatch_log, list):
        dispatch_info = {
            "last_dispatch_date": str(dispatch_log[-1]) if dispatch_log else "",
            "total_dispatches": len(dispatch_log),
        }
    else:
        dispatch_info = {"last_dispatch_date": "", "total_dispatches": 0}

    fellowship_hist = _safe_load_json(sdir / "fellowship_history.json")
    if isinstance(fellowship_hist, dict):
        alerts_map = fellowship_hist.get("alerts") if isinstance(fellowship_hist.get("alerts"), dict) else fellowship_hist
        fellowship_info = {"tracked_alerts_count": len(alerts_map)}
    else:
        fellowship_info = {"tracked_alerts_count": 0}

    ci_result = run_ci_guard(root)

    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "platform_version": contract.get("platform_version", "2.0"),
        "goal_summary": {
            "total": len(goals),
            **status_counts,
        },
        "goals": [
            {"id": g["id"], "title": g["title"], "status": g["status"]}
            for g in goals
        ],
        "learning": {
            "live_runs_count": len(live_runs),
            "dry_runs_count": len(dry_runs),
            "latest_live_date": (latest_live or {}).get("date", ""),
            "latest_goal_scorecard": (latest_live or {}).get("goal_scorecard"),
            "adaptive_policy": learning_state.get("adaptive_policy") or {},
            "top_skill_gaps": top_skill_gaps,
        },
        "dispatch": dispatch_info,
        "fellowships": fellowship_info,
        "ci_guard": {
            "passed": ci_result["passed"],
            "checks_count": len(ci_result["checks"]),
            "failures": ci_result["failures"],
        },
    }


def render_daily_control_report(
    run_snapshot: Dict[str, Any],
    learning_res: Dict[str, Any],
    contract: Dict[str, Any],
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Renders the unified daily control report (Markdown) and persists both:
      - `<output_dir>/workflow_reviews/daily_control_report_<date>.md`
      - `<output_dir>/state/admin_status.json`
    """
    is_dry = bool(run_snapshot.get("dry_run", learning_res.get("dry_run", False)))
    mode_badge = "[DRY-RUN]" if is_dry else "[LIVE]"
    delivery = run_snapshot.get("delivery") or {}
    run_date = str(
        run_snapshot.get("date")
        or delivery.get("wat_date")
        or datetime.date.today().isoformat()
    )

    scorecard = learning_res.get("goal_scorecard") or {}
    next_plan = learning_res.get("next_adaptive_policy") or {}
    goals_scores = scorecard.get("goals") or {}
    g1 = goals_scores.get("g1_discovery_eligibility") or {}
    g2 = goals_scores.get("g2_filtering_ranking") or {}
    g3 = goals_scores.get("g3_tailoring_quality") or {}
    g4 = goals_scores.get("g4_delivery_sla_0800_wat") or {}

    contract_goals = contract.get("goals") or []
    implemented_n = sum(1 for g in contract_goals if g.get("status") == "implemented")
    partial_n = sum(1 for g in contract_goals if g.get("status") == "partial")
    pending_n = sum(1 for g in contract_goals if g.get("status") == "pending")

    lines = [
        f"# {mode_badge} Career Platform V2 — Daily Control Report ({run_date})",
        "",
        f"**Run Mode:** `{mode_badge}` | "
        f"**Run Alignment Score:** **{scorecard.get('overall_score', 0.0)}/100 (Grade {scorecard.get('grade', 'N/A')})** | "
        f"**Platform Contract:** `{implemented_n} implemented / {partial_n} partial / {pending_n} pending`",
        "",
        "## 1. Run Scorecard (Non-Inflated Rubric)",
        "| Dimension | Score | Signal |",
        "|---|---:|---|",
        f"| Discovery & Geo-Eligibility | {g1.get('score', 0)}/25 | {g1.get('eligible', 0)} eligible across {g1.get('unique_companies', 0)} employers |",
        f"| Filtering & Ranking Spread | {g2.get('score', 0)}/25 | Top fit {g2.get('top_score', 0):.1f}%, spread {g2.get('score_spread', 0):.1f} pts |",
        f"| Tailoring Quality & Grounding | {g3.get('score', 0)}/25 | {g3.get('tailored', 0)} packages, {g3.get('llm_succeeded', 0)} LLM-verified, {g3.get('fact_rejects', 0)} Fact-Judge blocks |",
        f"| 08:00 AM WAT Delivery SLA | {g4.get('score', 0)}/25 | {g4.get('status', 'unknown')} |",
        "",
        "## 2. Platform Goal Contract Status (G1–G8)",
        "| Goal | Title | Status |",
        "|---|---|---|",
    ]
    for g in contract_goals:
        lines.append(f"| {g.get('id')} | {g.get('title')} | `{g.get('status')}` |")

    lines.extend([
        "",
        "## 3. Adaptive Discovery Policy (Next Run)",
        f"- **Rotation Mode:** `{next_plan.get('rotation_mode', 'sequential')}`",
        "- **ATS Budgets:** "
        + (
            ", ".join(f"`{k}={v}`" for k, v in (next_plan.get("boards_by_provider") or {}).items())
            or "default"
        ),
    ])
    for reason in next_plan.get("reasons") or []:
        lines.append(f"- {reason}")

    gaps = scorecard.get("gaps") or []
    if gaps:
        lines.extend(["", "## 4. Detected Gaps"])
        for idx, gap in enumerate(gaps, 1):
            lines.append(f"{idx}. {gap}")

    md_text = "\n".join(lines) + "\n"
    report_path = ""
    admin_status_path = ""

    if output_dir:
        out_root = Path(output_dir)
        reviews_dir = out_root / "workflow_reviews"
        reviews_dir.mkdir(parents=True, exist_ok=True)
        rp = reviews_dir / f"daily_control_report_{run_date}.md"
        rp.write_text(md_text, encoding="utf-8")
        report_path = str(rp.resolve())

        state_dir = out_root / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        status_payload = {
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "date": run_date,
            "dry_run": is_dry,
            "mode_badge": mode_badge,
            "goal_summary": {
                "total": len(contract_goals),
                "implemented": implemented_n,
                "partial": partial_n,
                "pending": pending_n,
            },
            "goals": [
                {"id": g.get("id"), "title": g.get("title"), "status": g.get("status")}
                for g in contract_goals
            ],
            "latest_goal_scorecard": scorecard,
            "next_adaptive_policy": next_plan,
        }
        ap = state_dir / "admin_status.json"
        tmp = ap.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(status_payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(ap)
        admin_status_path = str(ap.resolve())

    return {
        "date": run_date,
        "dry_run": is_dry,
        "mode_badge": mode_badge,
        "markdown": md_text,
        "report_path": report_path,
        "admin_status_path": admin_status_path,
    }
