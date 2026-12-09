"""
Validation-First LLM Tailoring Agent & Anti-Hallucination Fact Judge.
Module: tailoring.llm_tailor

Implements a multi-stage agent chain using Python standard library (zero new deps):
  1. JD Signal Extractor -> extracts real technical/domain focus from job description.
  2. LLM Writer Agent -> calls free GitHub Models (models.github.ai via GITHUB_TOKEN
     with `models: read` in GitHub Actions), Gemini API (GEMINI_API_KEY), or OpenAI
     (OPENAI_API_KEY) when available and enabled.
  3. Deterministic Fact Judge -> cross-checks every generated percentage, duration,
     metric, company, and banned buzzword against the candidate's Single Source of Truth
     (CandidateProfile). Performs one self-healing retry on violation, otherwise falls
     back cleanly to the upgraded JD-grounded deterministic writer.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config.settings import load_dotenv_file, parse_bool
from ingestion.models import CandidateProfile

logger = logging.getLogger(__name__)

_TELEMETRY_LOCK = threading.Lock()
_LLM_TELEMETRY: Dict[str, Any] = {
    "provider": "none",
    "model": "",
    "calls": 0,
    "llm_succeeded": 0,
    "fact_judge_retries": 0,
    "fact_judge_rejections": 0,
    "deterministic_fallbacks": 0,
    "last_error_reason": "",
}


def reset_llm_tailor_telemetry() -> None:
    """Resets per-run LLM tailoring & Fact Judge telemetry counters."""
    with _TELEMETRY_LOCK:
        _LLM_TELEMETRY.update({
            "provider": "none",
            "model": "",
            "calls": 0,
            "llm_succeeded": 0,
            "fact_judge_retries": 0,
            "fact_judge_rejections": 0,
            "deterministic_fallbacks": 0,
            "last_error_reason": "",
        })


def get_llm_tailor_telemetry() -> Dict[str, Any]:
    """Returns a copy of per-run LLM tailoring & Fact Judge telemetry."""
    with _TELEMETRY_LOCK:
        return dict(_LLM_TELEMETRY)


def _bump_telemetry(field: str, delta: int = 1, **extra: Any) -> None:
    with _TELEMETRY_LOCK:
        if field:
            _LLM_TELEMETRY[field] = int(_LLM_TELEMETRY.get(field, 0)) + delta
        for k, v in extra.items():
            if v is not None:
                _LLM_TELEMETRY[k] = v

LLM_USER_AGENT = "CareerAutomation/1.0 (+https://nice-major.github.io/Nice-Major/; TailoringAgent)"
DEFAULT_TIMEOUT_SEC = 25

BANNED_BUZZWORDS = (
    "rockstar",
    "rock star",
    "ninja",
    "guru",
    "wizard",
    "passionate evangelist",
    "unicorn",
    "10x engineer",
)

ROBOTIC_PHRASES = (
    "my profile summarizes",
    "my profile lists",
    "the profile records",
    "skills listed in my profile",
    "relevant profile experience includes",
)

# Tiered Fact Judge v2 Allowlist definitions
DEFAULT_PURSUING_SKILLS: Tuple[str, ...] = (
    "Wireshark",
    "tcpdump",
    "NetFlow",
    "EDR",
    "MITRE ATT&CK",
    "SIEM",
    "IDS/IPS",
    "NIST SP 800-61",
    "Cyber Kill Chain",
    "SOC Alert Triage",
)

_PURSUING_QUALIFIER_RE = re.compile(
    r"\b(?:pursuing|studying|training|in\s+progress|preparing|coursework|exam\s+prep(?:aration)?)\b",
    re.IGNORECASE,
)

_JD_REFERENCE_RE = re.compile(
    r"\b(?:your|team'?s?|organization'?s?|company'?s?|role'?s?|roadmap|requirements?|standards?|aligns?\s+(?:well\s+)?with|support\s+your)\b",
    re.IGNORECASE,
)

_CANDIDATE_CERT_CLAIM_RE = re.compile(
    r"\b(?:i\s+am|i\s+hold|i\s+have|i\s+earned|i\s+obtained|i\s+passed|i\s+achieved|i\s+led|holding|certified|earned|obtained|passed|my\s+credentials?|my\s+certifications?)\b",
    re.IGNORECASE,
)

_UNHELD_CERT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("CKA", re.compile(r"(?<!\w)(?:cka|certified\s+kubernetes\s+administrator)(?!\w)", re.IGNORECASE)),
    ("CKAD", re.compile(r"(?<!\w)(?:ckad|certified\s+kubernetes\s+application\s+developer)(?!\w)", re.IGNORECASE)),
    ("CKS", re.compile(r"(?<!\w)(?:cks|certified\s+kubernetes\s+security\s+specialist)(?!\w)", re.IGNORECASE)),
    ("AZ-104", re.compile(r"(?<!\w)(?:az[-\s]?104|azure\s+administrator\s+associate)(?!\w)", re.IGNORECASE)),
    ("AZ-305", re.compile(r"(?<!\w)(?:az[-\s]?305|azure\s+solutions\s+architect\s+expert)(?!\w)", re.IGNORECASE)),
    ("AZ-400", re.compile(r"(?<!\w)(?:az[-\s]?400|devops\s+engineer\s+expert)(?!\w)", re.IGNORECASE)),
    ("AZ-500", re.compile(r"(?<!\w)(?:az[-\s]?500|azure\s+security\s+engineer)(?!\w)", re.IGNORECASE)),
    ("CISSP", re.compile(r"(?<!\w)cissp(?!\w)", re.IGNORECASE)),
    ("CISM", re.compile(r"(?<!\w)cism(?!\w)", re.IGNORECASE)),
    ("CISA", re.compile(r"(?<!\w)cisa(?!\w)", re.IGNORECASE)),
    ("GCP ACE", re.compile(r"(?<!\w)(?:gcp\s+ace|google\s+cloud\s+associate\s+cloud\s+engineer|professional\s+cloud\s+architect)(?!\w)", re.IGNORECASE)),
    ("AWS Solutions Architect Professional", re.compile(r"(?<!\w)(?:aws(?:\s+certified)?\s+solutions\s+architect\s*[-–]?\s*professional|sap-c02)(?!\w)", re.IGNORECASE)),
    ("AWS DevOps Engineer Professional", re.compile(r"(?<!\w)(?:aws(?:\s+certified)?\s+devops\s+engineer\s*[-–]?\s*professional|dop-c02)(?!\w)", re.IGNORECASE)),
    ("RHCE/RHCSA", re.compile(r"(?<!\w)(?:rhce|rhcsa)(?!\w)", re.IGNORECASE)),
    ("CCNA/CCNP", re.compile(r"(?<!\w)(?:ccna|ccnp)(?!\w)", re.IGNORECASE)),
    ("CompTIA Security+", re.compile(r"(?<!\w)(?:comptia\s+security\+|security\+)(?!\w)", re.IGNORECASE)),
    ("SOC 2", re.compile(r"(?<!\w)soc\s*2(?!\w)", re.IGNORECASE)),
)

_CANONICAL_PROFILE_JSON_PATH = Path(__file__).resolve().parent.parent / "data" / "profile-data.json"


def _split_sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _split_clauses(text: str) -> List[str]:
    clauses: List[str] = []
    for sent in _split_sentences(text):
        for part in re.split(r";|,\s+(?:and|while|whereas|complementing)\s+", sent, flags=re.IGNORECASE):
            if part.strip():
                clauses.append(part.strip())
    return clauses


def _token_boundary_re(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def _load_pursuing_skills_for_profile(profile: CandidateProfile) -> List[str]:
    """Resolves pursuing-only skills (excluded from core verified skillsMatrix & experience)."""
    raw_pursuing: List[str] = []
    attr_val = getattr(profile, "pursuing_skills", None)
    if isinstance(attr_val, (list, tuple)):
        raw_pursuing.extend(str(s).strip() for s in attr_val if str(s).strip())

    # If this is the canonical candidate profile (or tracks CyberOps), also read pursuingSkills from SSOT JSON
    full_name = (profile.candidate.full_name or "").lower()
    has_cyberops = any("cyberops" in (c.name or "").lower() for c in profile.certifications)
    if not raw_pursuing and ("aniekwe" in full_name or has_cyberops):
        try:
            if _CANONICAL_PROFILE_JSON_PATH.is_file():
                raw_json = json.loads(_CANONICAL_PROFILE_JSON_PATH.read_text(encoding="utf-8"))
                json_pursuing = raw_json.get("pursuingSkills", [])
                if isinstance(json_pursuing, list):
                    raw_pursuing.extend(str(s).strip() for s in json_pursuing if str(s).strip())
        except (OSError, ValueError):
            pass
        if not raw_pursuing:
            raw_pursuing.extend(DEFAULT_PURSUING_SKILLS)

    # Filter out any term legitimately present in verified core skillsMatrix or experience bullets
    verified_parts: List[str] = list(profile.get_skills_flat())
    for exp in profile.experience:
        for b in exp.bullets:
            verified_parts.append(b if isinstance(b, str) else b.get("text", ""))
    verified_corpus = " ".join(str(p or "") for p in verified_parts)

    filtered: List[str] = []
    seen: Set[str] = set()
    for skill in raw_pursuing:
        key = skill.lower()
        if key in seen:
            continue
        if _token_boundary_re(skill).search(verified_corpus):
            continue
        seen.add(key)
        filtered.append(skill)
    return filtered


def _verify_tiered_allowlist(
    generated_text: str,
    profile: CandidateProfile,
    job_text: str = "",
) -> List[str]:
    """
    Fact Judge v2 tiered SSOT verification:
      1. Blocks unheld certifications (CKA, CKAD, AZ-104, AZ-305, CISSP, GCP ACE, SOC 2, etc.)
         unless explicitly held in `profile.certifications` or referenced strictly as a JD-only requirement.
      2. Blocks `pursuingSkills` (e.g., Wireshark, MITRE ATT&CK, SIEM) unless explicitly qualified
         in the same sentence by pursuing/studying/training/in progress.
      3. Blocks misattributing project-only technologies (e.g., NovaPay AWS SAM/DynamoDB or
         sre-assessment Elastic Stack/OpenTelemetry) to production employers (GVOC, TeKnowledge, etc.).
    """
    errors: List[str] = []
    sentences = _split_sentences(generated_text)
    jd_text = job_text or ""

    # --- Tier 1: Unheld certifications ---
    held_certs_text = " ".join(
        f"{c.name} {c.issuer}"
        for c in profile.certifications
        if not str(c.status or "").lower().startswith(("pursuing", "in progress"))
    )
    for cert_label, cert_re in _UNHELD_CERT_PATTERNS:
        if cert_re.search(held_certs_text):
            continue
        for sent in sentences:
            if not cert_re.search(sent):
                continue
            in_jd = bool(jd_text and cert_re.search(jd_text))
            is_jd_only_phrasing = (
                in_jd
                and bool(_JD_REFERENCE_RE.search(sent))
                and not bool(_CANDIDATE_CERT_CLAIM_RE.search(sent))
            )
            if not is_jd_only_phrasing:
                errors.append(
                    f"Unheld certification/credential '{cert_label}' cited outside verified SSOT certifications."
                )
                break

    # --- Tier 2: Pursuing skills qualification ---
    pursuing_skills = _load_pursuing_skills_for_profile(profile)
    for skill in pursuing_skills:
        skill_re = _token_boundary_re(skill)
        for sent in sentences:
            if skill_re.search(sent) and not _PURSUING_QUALIFIER_RE.search(sent):
                errors.append(
                    f"Pursuing-only skill '{skill}' cited without pursuing/studying/training/in progress qualifier."
                )
                break

    # --- Tier 3: Project-scoped tools vs. employment attribution ---
    if profile.projects and profile.experience:
        employment_corpus_parts: List[str] = list(profile.get_skills_flat())
        employer_patterns: List[Tuple[str, re.Pattern[str]]] = []
        for exp in profile.experience:
            comp = str(exp.company or "").strip()
            if comp:
                employer_patterns.append((comp, _token_boundary_re(comp)))
                # Also match short forms like "Access Bank" or parenthetical acronym like "NAMA"
                short_comp = re.sub(r"\s+plc$", "", comp, flags=re.IGNORECASE).strip()
                if short_comp and short_comp.lower() != comp.lower():
                    employer_patterns.append((comp, _token_boundary_re(short_comp)))
                for acro in re.findall(r"\(([A-Z]{2,})\)", comp):
                    employer_patterns.append((comp, _token_boundary_re(acro)))
            for b in exp.bullets:
                employment_corpus_parts.append(b if isinstance(b, str) else b.get("text", ""))
        employment_corpus = " ".join(str(p or "") for p in employment_corpus_parts)

        clauses = _split_clauses(generated_text)
        for proj in profile.projects:
            if not isinstance(proj, dict):
                continue
            proj_name = str(proj.get("name", "")).strip()
            repo_url = str(proj.get("repo_url", "")).strip()
            repo_slug = repo_url.rstrip("/").split("/")[-1] if repo_url else ""
            proj_label = repo_slug or proj_name or "project"

            # Project attribution identifiers (if present in the same clause, tool is attributed to the project)
            proj_identifiers: List[str] = []
            if repo_slug:
                proj_identifiers.append(repo_slug)
            if proj_name:
                first_chunk = re.split(r"\s*[—–-]\s*", proj_name)[0].strip()
                if first_chunk:
                    proj_identifiers.append(first_chunk)
            proj_identifiers.extend([
                "independent project",
                "public repository",
                "github repository",
                "portfolio project",
                "personal project",
            ])
            proj_id_res = [_token_boundary_re(pid) for pid in proj_identifiers if len(pid) >= 3]

            # Identify tools unique to this project (not in verified employment bullets or core skillsMatrix)
            project_only_tools: List[str] = []
            for tech in proj.get("technologies", []) or []:
                tech_str = str(tech).strip()
                if len(tech_str) < 3:
                    continue
                if not _token_boundary_re(tech_str).search(employment_corpus):
                    project_only_tools.append(tech_str)

            for tool in project_only_tools:
                tool_re = _token_boundary_re(tool)
                flagged = False
                for clause in clauses:
                    if not tool_re.search(clause):
                        continue
                    has_project_ref = any(pid_re.search(clause) for pid_re in proj_id_res)
                    if has_project_ref:
                        continue
                    for emp_name, emp_re in employer_patterns:
                        if emp_re.search(clause):
                            errors.append(
                                f"Project-only technology '{tool}' (from {proj_label}) misattributed to employer '{emp_name}'."
                            )
                            flagged = True
                            break
                    if flagged:
                        break

    return errors


def _env_value(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    return load_dotenv_file().get(name, "").strip()


def resolve_llm_endpoint() -> Optional[Dict[str, str]]:
    """
    Resolves an available OpenAI-compatible chat-completions endpoint from env/.env.
    Priority:
      1. GitHub Models (free in GitHub Actions via GITHUB_TOKEN + models: read)
      2. Google Gemini API (GEMINI_API_KEY via OpenAI-compatible endpoint)
      3. OpenAI API (OPENAI_API_KEY)
    Returns None if TAILOR_LLM_ENABLED=false or no token is configured.
    """
    enabled_raw = _env_value("TAILOR_LLM_ENABLED")
    if enabled_raw and not parse_bool(enabled_raw, default=True):
        return None

    custom_model = _env_value("TAILOR_LLM_MODEL")

    gh_token = _env_value("GITHUB_MODELS_TOKEN") or _env_value("GITHUB_TOKEN")
    if gh_token:
        return {
            "provider": "github_models",
            "url": "https://models.github.ai/inference/chat/completions",
            "api_key": gh_token,
            "model": custom_model or "openai/gpt-4o-mini",
        }

    gemini_key = _env_value("GEMINI_API_KEY")
    if gemini_key:
        return {
            "provider": "gemini",
            "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "api_key": gemini_key,
            "model": custom_model or "gemini-2.5-flash",
        }

    openai_key = _env_value("OPENAI_API_KEY")
    if openai_key:
        return {
            "provider": "openai",
            "url": "https://api.openai.com/v1/chat/completions",
            "api_key": openai_key,
            "model": custom_model or "gpt-4o-mini",
        }

    return None


def _build_ssot_corpus(profile: CandidateProfile) -> str:
    """Flattens all verified text from the candidate's Single Source of Truth."""
    parts: List[str] = []
    cand = profile.candidate
    parts.extend([
        cand.full_name,
        cand.location,
        cand.commitment,
        " ".join(cand.mobility_categories),
    ])
    edu = profile.education or cand.education
    if edu:
        parts.extend([edu.degree, edu.institution, edu.period, edu.major])
    for cert in profile.certifications:
        parts.extend([cert.name, cert.issuer, cert.status, cert.issue_date, cert.expiration_date, cert.year])
    for metric in profile.kpi_metrics:
        parts.extend([metric.value, metric.metric, metric.context])
    for cat in profile.role_categories.values():
        parts.extend([cat.category_title, cat.headline, cat.summary, " ".join(cat.target_titles)])
    parts.extend(profile.get_skills_flat())
    for exp in profile.experience:
        parts.extend([exp.company, exp.location, exp.period, exp.role])
        parts.extend(exp.titles.values())
        for b in exp.bullets:
            parts.append(b if isinstance(b, str) else b.get("text", ""))
    for proj in profile.projects:
        parts.append(str(proj.get("name", "")))
        parts.append(str(proj.get("description", "")))
        parts.extend(str(t) for t in proj.get("technologies", []))
    return " ".join(str(p or "") for p in parts)


def _extract_numeric_claims(text: str) -> Set[str]:
    """Extracts percentages and quantified claims (e.g. '99.9%', '15 minutes', '5+ years')."""
    claims: Set[str] = set()
    lower = text.lower()
    for match in re.findall(r"(?:[<>]\s*)?\d+(?:\.\d+)?%", lower):
        claims.add(re.sub(r"\s+", "", match))
    for match in re.findall(r"\b\d+\+?\s*(?:years?|yrs?|months?|minutes?|mins?|hours?|hrs?)\b", lower):
        claims.add(re.sub(r"\s+", " ", match))
    return claims


def verify_grounded_text(
    generated_text: str,
    profile: CandidateProfile,
    job_text: str = "",
) -> Tuple[bool, List[str]]:
    """
    Deterministic Anti-Hallucination Fact Judge.
    Verifies that generated prose contains zero fabricated metrics/percentages,
    zero banned buzzwords, zero Credly links, and zero robotic placeholder copy.
    """
    errors: List[str] = []
    if not generated_text or not generated_text.strip():
        return False, ["Generated text is empty."]

    lower = generated_text.lower()
    if "credly.com" in lower or "youracclaim.com" in lower:
        errors.append("Forbidden external tracker link (Credly/YourAcclaim) detected.")

    for buzz in BANNED_BUZZWORDS:
        if buzz in lower:
            errors.append(f"Banned buzzword detected: '{buzz}'.")

    for robotic in ROBOTIC_PHRASES:
        if robotic in lower:
            errors.append(f"Robotic template phrasing detected: '{robotic}'.")

    # Verify every numeric percentage or duration claim appears in the SSOT profile (or JD)
    ssot_corpus = _build_ssot_corpus(profile).lower()
    ssot_compact = re.sub(r"\s+", "", ssot_corpus)
    jd_lower = (job_text or "").lower()
    jd_compact = re.sub(r"\s+", "", jd_lower)

    for claim in _extract_numeric_claims(generated_text):
        claim_compact = re.sub(r"\s+", "", claim)
        if claim in ssot_corpus or claim_compact in ssot_compact:
            continue
        # Allow numeric figures that were explicitly stated in the target JD (e.g., "12-month fellowship")
        if claim in jd_lower or claim_compact in jd_compact:
            continue
        # Normalize "<15 minutes" vs "under 15 minutes"
        if "15" in claim and ("under 15 minutes" in ssot_corpus or "<15" in ssot_compact):
            continue
        errors.append(f"Unverified numeric claim '{claim}' not found in candidate profile SSOT.")

    # Fact Judge v2 tiered SSOT allowlist checks (unheld certs, pursuing skills, project attribution)
    errors.extend(_verify_tiered_allowlist(generated_text, profile, job_text=job_text))

    return len(errors) == 0, errors


def _call_chat_completion(
    endpoint: Dict[str, str],
    messages: List[Dict[str, str]],
    max_tokens: int = 900,
    temperature: float = 0.35,
    timeout: int = DEFAULT_TIMEOUT_SEC,
) -> Optional[str]:
    """Calls an OpenAI-compatible chat completion API using Python stdlib urllib."""
    payload = {
        "model": endpoint["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    req = Request(
        endpoint["url"],
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {endpoint['api_key']}",
            "Content-Type": "application/json",
            "User-Agent": LLM_USER_AGENT,
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            data = json.loads(resp.read(512 * 1024).decode("utf-8", errors="replace"))
            choices = data.get("choices", [])
            if choices and isinstance(choices[0], dict):
                content = (choices[0].get("message") or {}).get("content", "")
                return str(content).strip() or None
    except (HTTPError, URLError, OSError, ValueError, KeyError) as exc:
        logger.debug("LLM tailoring call (%s) skipped: %s", endpoint.get("provider"), exc)
        _bump_telemetry("", 0, last_error_reason=f"{endpoint.get('provider')}: {type(exc).__name__}")
    return None


def _profile_summary_payload(profile: CandidateProfile, target_role: str) -> Dict[str, Any]:
    """Compact JSON payload of strictly verified candidate SSOT facts for LLM grounding."""
    lens = profile.get_role_lens(target_role)
    edu = profile.education or profile.candidate.education
    return {
        "name": profile.candidate.full_name,
        "location": profile.candidate.location,
        "mobility": profile.candidate.mobility_categories,
        "education": f"{edu.degree}, {edu.institution} ({edu.period})" if edu else "",
        "certifications": [
            f"{c.name} ({c.issuer}, {c.status})"
            for c in profile.certifications
            if not c.status.lower().startswith("expired")
        ],
        "verified_kpis": [
            f"{m.value} {m.metric} ({m.context})" for m in profile.kpi_metrics
        ],
        "skills": profile.get_skills_flat()[:35],
        "independent_projects": [
            {
                "name": str(p.get("name", "")),
                "repo_url": str(p.get("repo_url", "")),
                "technologies": list(p.get("technologies", [])),
            }
            for p in profile.projects
            if isinstance(p, dict)
        ],
        "experience": [
            {
                "company": e.get("company", ""),
                "role": e.get("role", ""),
                "period": e.get("period", ""),
                "bullets": [b if isinstance(b, str) else b.get("text", "") for b in e.get("bullets", [])],
            }
            for e in (lens.experience or [ex.to_dict() for ex in profile.experience])
        ],
    }


def draft_llm_cover_letter_paragraphs(
    profile: CandidateProfile,
    job_text: str,
    target_role: str,
    company_name: str,
    tone: str = "professional",
    caller: Optional[Any] = None,
) -> Optional[List[str]]:
    """
    Uses an LLM writer agent + deterministic Fact Judge (with 1 self-healing retry)
    to draft 4 tailored, human-grade cover letter paragraphs grounded strictly in `profile`.
    Returns None if no LLM is configured/enabled or if fact verification fails.
    """
    if not job_text or not job_text.strip() or not profile.experience:
        return None
    endpoint = resolve_llm_endpoint() if caller is None else {"provider": "mock", "url": "", "api_key": "", "model": "mock"}
    if not endpoint:
        _bump_telemetry("deterministic_fallbacks", 1, last_error_reason="no LLM token configured or disabled")
        return None
    _bump_telemetry("calls", 1, provider=endpoint.get("provider", ""), model=endpoint.get("model", ""))

    call_fn = caller or _call_chat_completion
    ssot_json = json.dumps(_profile_summary_payload(profile, target_role), ensure_ascii=False)
    jd_excerpt = re.sub(r"\s+", " ", job_text).strip()[:3200]

    system_msg = (
        "You are an executive technical career writer drafting a bespoke, recruiter-ready cover letter. "
        "STRICT FACTUALITY RULES:\n"
        "1. Use ONLY facts, metrics, tools, employers, degrees, and certifications present in CANDIDATE_SSOT.\n"
        "2. NEVER invent metrics, years of experience, employers, or skills not in CANDIDATE_SSOT.\n"
        "3. Directly connect the candidate's verified achievements to the specific needs in JOB_DESCRIPTION.\n"
        "4. Write natural, concise, confident first-person prose—NEVER write phrases like 'My profile lists' "
        "or 'The profile records', and NEVER use clichés (rockstar, ninja, guru, wizard).\n"
        "5. Return ONLY a JSON object: {\"paragraphs\": [\"p1\", \"p2\", \"p3\", \"p4\"]} (3 to 4 tight paragraphs, "
        "total 260-360 words, no salutation or sign-off)."
    )
    user_msg = (
        f"TARGET_ROLE: {target_role}\n"
        f"COMPANY: {company_name or 'Hiring Team'}\n"
        f"TONE: {tone}\n\n"
        f"CANDIDATE_SSOT:\n{ssot_json}\n\n"
        f"JOB_DESCRIPTION:\n{jd_excerpt}"
    )

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_msg},
    ]

    for attempt in range(2):
        raw = call_fn(endpoint, messages)
        if not raw:
            _bump_telemetry("deterministic_fallbacks", 1)
            return None
        # Strip optional markdown code fences
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
        try:
            parsed = json.loads(cleaned)
            paragraphs = parsed.get("paragraphs", []) if isinstance(parsed, dict) else []
            paragraphs = [str(p).strip() for p in paragraphs if str(p).strip()]
        except json.JSONDecodeError:
            paragraphs = []

        if len(paragraphs) < 2:
            if attempt == 0:
                _bump_telemetry("fact_judge_retries", 1)
                messages.append({"role": "assistant", "content": raw})
                messages.append({
                    "role": "user",
                    "content": "Return valid JSON strictly matching {\"paragraphs\": [\"p1\", \"p2\", \"p3\", \"p4\"]}.",
                })
                continue
            _bump_telemetry("deterministic_fallbacks", 1)
            return None

        joined = "\n\n".join(paragraphs)
        ok, violations = verify_grounded_text(joined, profile, job_text=job_text)
        if ok:
            logger.info("LLM cover letter verified clean by Fact Judge (%s).", endpoint.get("provider"))
            _bump_telemetry("llm_succeeded", 1)
            return paragraphs

        logger.warning("LLM cover letter failed Fact Judge (attempt %d): %s", attempt + 1, violations)
        if attempt == 0:
            _bump_telemetry("fact_judge_retries", 1)
            messages.append({"role": "assistant", "content": raw})
            messages.append({
                "role": "user",
                "content": (
                    "Fact-verification failed for these exact reasons:\n- "
                    + "\n- ".join(violations)
                    + "\nRewrite removing every unverified claim and return valid JSON {\"paragraphs\": [...]}."
                ),
            })

    _bump_telemetry("fact_judge_rejections", 1)
    _bump_telemetry("deterministic_fallbacks", 1)
    return None


def draft_llm_cv_summary(
    profile: CandidateProfile,
    job_text: str,
    target_role: str,
    caller: Optional[Any] = None,
) -> Optional[str]:
    """
    Uses an LLM writer agent + deterministic Fact Judge to craft a sharp 3-sentence
    JD-specific CV Professional Summary grounded strictly in `profile`.
    """
    if not job_text or not job_text.strip() or not profile.experience:
        return None
    endpoint = resolve_llm_endpoint() if caller is None else {"provider": "mock", "url": "", "api_key": "", "model": "mock"}
    if not endpoint:
        _bump_telemetry("deterministic_fallbacks", 1, last_error_reason="no LLM token configured or disabled")
        return None
    _bump_telemetry("calls", 1, provider=endpoint.get("provider", ""), model=endpoint.get("model", ""))

    call_fn = caller or _call_chat_completion
    ssot_json = json.dumps(_profile_summary_payload(profile, target_role), ensure_ascii=False)
    jd_excerpt = re.sub(r"\s+", " ", job_text).strip()[:2800]

    messages = [
        {
            "role": "system",
            "content": (
                "You are an ATS resume strategist writing a 3-sentence Professional Summary tailored to JOB_DESCRIPTION. "
                "STRICT RULES: Use ONLY facts, metrics, tools, and certifications from CANDIDATE_SSOT. "
                "No first-person pronouns ('I', 'my'), no clichés, 55-85 words max, plain text only."
            ),
        },
        {
            "role": "user",
            "content": f"TARGET_ROLE: {target_role}\n\nCANDIDATE_SSOT:\n{ssot_json}\n\nJOB_DESCRIPTION:\n{jd_excerpt}",
        },
    ]

    for attempt in range(2):
        raw = call_fn(endpoint, messages, max_tokens=220, temperature=0.3)
        if not raw:
            _bump_telemetry("deterministic_fallbacks", 1)
            return None
        summary = re.sub(r"\s+", " ", raw.strip().strip('"'))
        ok, violations = verify_grounded_text(summary, profile, job_text=job_text)
        if ok and 120 <= len(summary) <= 750:
            _bump_telemetry("llm_succeeded", 1)
            return summary
        if attempt == 0:
            _bump_telemetry("fact_judge_retries", 1)
            messages.append({"role": "assistant", "content": raw})
            messages.append({
                "role": "user",
                "content": "Fix these fact-check issues and keep 55-85 words: " + "; ".join(violations or ["Length out of bounds"]),
            })

    _bump_telemetry("fact_judge_rejections", 1)
    _bump_telemetry("deterministic_fallbacks", 1)
    return None
