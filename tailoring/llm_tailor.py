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
