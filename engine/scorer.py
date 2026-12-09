"""
Multi-Dimensional Match Scorer and Gap Analysis Engine.
Module: engine.scorer
Feature: F07 (Multi-Dimensional Match Scorer)

Implements:
- 5-dimension weighted match scoring algorithm (0–100 scale):
  1. Skills Match (35%)
  2. Job Title Alignment (25%)
  3. Quantifiable Impact / KPI Metrics (15%)
  4. Geographic / Remote Mobility (15%)
  5. Certifications Alignment (10%)
- Output dataclass `MatchResult` with dual attribute & dictionary subscript access.
- Evaluates candidate fit, generates transparent score breakdown, matched/missing skills,
  and actionable recruitment recommendations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from engine.competency import (
    clean_html,
    detect_target_role,
    evaluate_title_alignment,
    extract_certifications,
    extract_keywords,
    ROLE_TAXONOMY,
)
from ingestion.models import CandidateProfile
from ingestion.parser import load_profile_from_dict


# ============================================================================
# 1. Dimension Weights Configuration
# ============================================================================

DIMENSION_WEIGHTS: Dict[str, float] = {
    "skills": 0.35,    # 35% Hard Technical Skills
    "title": 0.25,     # 25% Job Title Alignment
    "metrics": 0.15,   # 15% Quantifiable Impact / KPI Metrics
    "mobility": 0.15,  # 15% Geographic / Remote Mobility
    "certs": 0.10,     # 10% Certifications & Credentials
}

_IRRELEVANT_JOB_PATTERN = re.compile(
    r"\b(?:pastry|chef|baking|baker|culinary|croissant|chocolatier|nurse|nursing|doctor|"
    r"physician|dentist|veterinarian|lawyer|attorney|paralegal|carpenter|plumber|"
    r"electrician|realtor|real estate agent|hairdresser|barber)\b",
    flags=re.IGNORECASE,
)


# ============================================================================
# 2. Output Data Structure
# ============================================================================

@dataclass
class MatchResult:
    """
    Evaluated job match result.
    Adheres strictly to PROJECT.md:111 contract:
    - overall_score: float (0.0 to 100.0)
    - breakdown: dict[str, float]
    - matched_skills: list[str]
    - missing_skills: list[str]
    - target_role: str
    - rationale: str
    Provides dual attribute and dictionary subscript compatibility.
    """
    overall_score: float
    breakdown: Dict[str, float]
    matched_skills: List[str]
    missing_skills: List[str]
    target_role: str
    rationale: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall_score": self.overall_score,
            "breakdown": dict(self.breakdown),
            "matched_skills": list(self.matched_skills),
            "missing_skills": list(self.missing_skills),
            "target_role": self.target_role,
            "rationale": self.rationale,
        }

    def __getitem__(self, item: str) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        raise KeyError(item)

    def __contains__(self, item: str) -> bool:
        return hasattr(self, item)

    def get(self, item: str, default: Any = None) -> Any:
        return getattr(self, item, default)


# ============================================================================
# 3. Individual Dimension Evaluators
# ============================================================================

def _is_irrelevant_job(job_text: str) -> bool:
    """Detects non-technical, culinary, medical, legal, or trade occupations."""
    return bool(_IRRELEVANT_JOB_PATTERN.search(job_text))


def _extract_job_header(job_text: str) -> Tuple[str, str, str]:
    """Extract the title and optional location prefix used by the daily pipeline."""
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1\s*>", job_text, flags=re.IGNORECASE | re.DOTALL)
    if heading:
        title = clean_html(heading.group(1)).strip()
        return title, "", clean_html(job_text)

    cleaned = clean_html(job_text) if "<" in job_text else job_text
    first_line = next((line.strip() for line in cleaned.splitlines() if line.strip()), "")
    title, separator, location = first_line.partition("|")
    return title.strip(), location.strip() if separator else "", cleaned


def _score_skills(
    profile: CandidateProfile,
    jd_keywords: List[str]
) -> Tuple[float, List[str], List[str]]:
    """Evaluates technical skills overlap between candidate profile and JD."""
    if not jd_keywords:
        return 0.0, [], []

    cand_skills_lower = [s.lower().strip() for s in profile.get_skills_flat()]

    # Build verified corpus of candidate experience, projects, and ACTIVE certifications
    exp_proj_items: List[str] = []
    for exp in profile.experience:
        exp_proj_items.append(exp.role.lower())
        exp_proj_items.append(exp.company.lower())
        for b in exp.bullets:
            exp_proj_items.append(b.lower() if isinstance(b, str) else b.get("text", "").lower())
    for proj in (profile.projects or []):
        exp_proj_items.append(str(proj.get("name", "")).lower())
        exp_proj_items.append(str(proj.get("description", "")).lower())
        for tech in proj.get("technologies", []):
            exp_proj_items.append(str(tech).lower())

    extra_items: List[str] = list(exp_proj_items)
    for cert in profile.certifications:
        if cert.is_active:
            extra_items.append(cert.name.lower())
    for cat in profile.role_categories.values():
        if hasattr(cat, "headline") and cat.headline:
            extra_items.append(cat.headline.lower())
        if hasattr(cat, "summary") and cat.summary:
            extra_items.append(cat.summary.lower())
        for kw_item in getattr(cat, "core_keywords", []):
            extra_items.append(str(kw_item).lower())
        for tt_item in getattr(cat, "target_titles", []):
            extra_items.append(str(tt_item).lower())

    exp_proj_corpus = " ".join(exp_proj_items)
    corpus_text = " ".join(cand_skills_lower + extra_items)

    matched: List[str] = []
    missing: List[str] = []
    depth_weight_sum = 0.0

    # Common acronym and synonym mappings
    SYNONYM_EXPANSIONS: Dict[str, List[str]] = {
        "rca": ["root cause", "root-cause", "rca", "incident resolution"],
        "azure app service": ["azure app service", "app service"],
        "entra id": ["entra", "azure ad", "active directory"],
        "azure ad": ["azure ad", "active directory", "entra"],
        "telemetry": ["telemetry", "distributed tracing", "tracing", "application insights", "azure monitor"],
        "support": ["support", "incident management", "l3", "troubleshooting"],
        "k8s": ["kubernetes", "kcna", "aks", "eks"],
        "iac": ["infrastructure as code", "terraform", "bicep", "arm"],
        "ci/cd": ["ci/cd", "github actions", "azure devops", "pipeline"],
        "container": ["docker", "podman", "container", "kubernetes"],
        "uptime": ["uptime", "sla", "high availability", "ha"],
        "large language models (llms)": ["llm", "llms", "large language model", "openai", "azure openai", "ai foundry"],
        "machine learning (ml)": ["machine learning", "mlops", "databricks", "ai prediction", "ai foundry"],
        "predictive analytics": ["prediction accuracy", "predictive", "ai prediction", "forecasting"],
        "data pipelines": ["data pipeline", "databricks", "etl", "telemetry", "pipelines"],
        "rag & knowledge retrieval": ["tsg", "wiki", "copilot", "retrieval", "knowledge base"],
        "git & version control": ["git", "github", "gitops", "version control"],
        "software engineering": ["software", "microservices", "python", "rest api", "computer science"],
        "ai decision-support systems": ["ai prediction", "storytelling", "azure openai", "decision"],
        "cisco cyberops": ["cyberops", "cbrops", "siem", "soc", "nist 800-61", "mitre"],
        "siem & security monitoring": ["siem", "soc", "azure monitor", "cloudwatch", "log analytics"],
        "soc operations": ["soc", "cyberops", "incident response", "triage"],
        "incident response (nist 800-61)": ["incident", "rca", "root-cause", "nist", "cyberops"],
    }

    for kw in jd_keywords:
        kw_lower = kw.lower().strip()
        in_skills_matrix = False
        in_corpus = False

        # 1. Direct or substring check in flat skills
        for cs in cand_skills_lower:
            if kw_lower == cs or kw_lower in cs or cs in kw_lower:
                in_skills_matrix = True
                break
            subparts = [p.strip() for p in re.split(r"[\(\)/,]", cs) if p.strip()]
            if any(kw_lower == sp or kw_lower in sp for sp in subparts):
                in_skills_matrix = True
                break

        # 2. Synonym expansion check against verified corpus
        kw_pattern = r"(?<![a-zA-Z0-9])" + re.escape(kw_lower) + r"(?![a-zA-Z0-9])"
        if re.search(kw_pattern, exp_proj_corpus):
            in_corpus = True
        elif kw_lower in SYNONYM_EXPANSIONS:
            for syn in SYNONYM_EXPANSIONS[kw_lower]:
                pattern = r"(?<![a-zA-Z0-9])" + re.escape(syn) + r"(?![a-zA-Z0-9])"
                if re.search(pattern, corpus_text):
                    in_corpus = True
                    break
        elif not in_skills_matrix and re.search(kw_pattern, corpus_text):
            in_corpus = True

        if in_skills_matrix or in_corpus:
            matched.append(kw)
            # Evidenced in both skills matrix AND experience/projects earns full depth credit
            depth_weight_sum += 1.0 if (in_skills_matrix and in_corpus) else 0.85
        else:
            missing.append(kw)

    # De-compressed scoring: 70% weighted coverage + 30% matched evidence depth (no blanket +10 bonus)
    coverage_score = (len(matched) / max(1, len(jd_keywords))) * 100.0
    depth_score = min(100.0, (depth_weight_sum / 5.0) * 100.0)
    raw_score = (0.70 * coverage_score) + (0.30 * depth_score)

    final_score = round(min(100.0, max(0.0, raw_score)), 2)
    return final_score, matched, missing


def _score_title(job_text: str) -> float:
    """
    Evaluates role title and seniority alignment using deterministic compound token rules:
    100.0 (exact target), 85.0 (composite/adjacent), 72.0 (seniority mismatch), 0.0 (unrelated/blocklisted).
    """
    if not job_text or not job_text.strip():
        return 0.0

    if _is_irrelevant_job(job_text):
        return 0.0

    title_text = _extract_job_header(job_text)[0]
    score, _ = evaluate_title_alignment(title_text)
    return score


_METRIC_PILLARS: List[Tuple[re.Pattern, float]] = [
    # Pillar 1 (+15): Uptime / SLA / High Availability
    (
        re.compile(
            r"(?:99\.9%|\buptime\b|\bsla\b|\bslo\b|\bsli\b|\bhigh availability\b|\bha\b|"
            r"\breliability\b|24/7|\bdisaster recovery\b|\bzero[- ]downtime\b)",
            flags=re.IGNORECASE,
        ),
        15.0,
    ),
    # Pillar 2 (+12): L3 / RCA / Incident Escalation
    (
        re.compile(
            r"(?:\brca\b|\broot[- ]cause\b|\bincident\b|\bl3\b|\btroubleshooting\b|"
            r"\bescalation\b|\btriage\b|\bpostmortem\b|\bon[- ]call\b)",
            flags=re.IGNORECASE,
        ),
        12.0,
    ),
    # Pillar 3 (+10): IaC / CI-CD / Provisioning Automation
    (
        re.compile(
            r"(?:\bprovisioning\b|\binfrastructure as code\b|\biac\b|\bterraform\b|"
            r"\bbicep\b|\bautomation\b|\bci/cd\b|\bcicd\b|\bpipeline\b|\bdeployment\b)",
            flags=re.IGNORECASE,
        ),
        10.0,
    ),
    # Pillar 4 (+8): AI / ML / LLM Production Workloads
    (
        re.compile(
            r"(?:\bai\b|\bopenai\b|\bmachine learning\b|\bml\b|\bmlops\b|"
            r"\bllm\b|\bllms\b|\bcopilot\b|\bpredictive\b|\bgenai\b)",
            flags=re.IGNORECASE,
        ),
        8.0,
    ),
    # Pillar 5 (+5): FinOps / SecOps / DevSecOps Governance
    (
        re.compile(
            r"(?:\bfinops\b|\bcost optimization\b|\bdevsecops\b|\bsecops\b|"
            r"\bvulnerability\b|\bzero[- ]trust\b|\bcompliance\b)",
            flags=re.IGNORECASE,
        ),
        5.0,
    ),
]


def _score_metrics(job_text: str) -> float:
    """
    Evaluates quantifiable impact and enterprise production SLA alignment.
    Baseline 50.0 + 5 word-boundary-safe KPI pillars (+15, +12, +10, +8, +5 = 100.0 max).
    """
    if not job_text or not job_text.strip():
        return 0.0

    if _is_irrelevant_job(job_text):
        return 0.0

    score = 50.0
    for pattern, points in _METRIC_PILLARS:
        if pattern.search(job_text):
            score += points

    return min(100.0, score)


def _score_mobility(job_text: str) -> Tuple[float, bool]:
    """
    Evaluates geographic eligibility, remote compatibility, and work authorization.
    Graded tiers:
    - 100.0: Explicit Nigeria / Africa / EMEA / Worldwide / UTC+1 / CET / WAT remote
    - 95.0: Explicit Visa Sponsorship
    - 90.0: Contract B2B / Research Fellowship (without remote/visa)
    - 86.0: Generic remote ('Remote', 'Remote-first', 'Remote-friendly')
    - 60.0: Neutral (unspecified / on-site without hard disqualifier)
    - 0.0: Disqualified
    Returns (score, has_hard_disqualifier).
    """
    if not job_text or not job_text.strip():
        return 0.0, False

    if _is_irrelevant_job(job_text):
        return 0.0, False

    from discovery.filters import (
        evaluate_opportunity_eligibility,
        has_explicit_compatible_remote_region,
    )

    title, location, cleaned = _extract_job_header(job_text)
    eligibility = evaluate_opportunity_eligibility({
        "title": title,
        "location": location,
        "description": cleaned,
    })

    if eligibility.disqualified:
        return 0.0, True
    if eligibility.remote_eligible_nigeria:
        if has_explicit_compatible_remote_region(f"{title} {location} {cleaned}"):
            return 100.0, False
        return 86.0, False
    if eligibility.visa_sponsorship:
        return 95.0, False
    if eligibility.contract_b2b:
        return 90.0, False
    if eligibility.research_fellowship:
        return 90.0, False
    return 60.0, False


def _score_certs(candidate: CandidateProfile, job_text: str) -> float:
    """
    Evaluates certification requirements against candidate's verified credentials.
    - No required certs in JD -> baseline 72.0
    - Direct active cert or degree match -> 1.0 credit
    - Adjacent active cert match (e.g. CKA w/ active KCNA, AWS sibling, ITIL) -> 0.65 credit
    - Pursuing / in-progress cert (e.g. Cisco CyberOps) -> 0.50 credit
    """
    if not job_text or not job_text.strip():
        return 0.0

    if _is_irrelevant_job(job_text):
        return 0.0

    req_certs = extract_certifications(job_text)

    if req_certs:
        cand_active_names = [c.name.lower() for c in candidate.certifications if c.is_active]
        cand_pursuing_names = [
            c.name.lower()
            for c in candidate.certifications
            if not c.is_active and any(
                tok in c.status.lower() for tok in ("pursuing", "progress", "training")
            )
        ]
        # Include verified degree
        if candidate.education or (candidate.candidate and candidate.candidate.education):
            cand_active_names.append("bachelor of science (b.sc.) in computer science")

        matched_certs = 0.0
        for rc in req_certs:
            rc_lower = rc.lower()
            if any(rc_lower in cn or cn in rc_lower for cn in cand_active_names):
                matched_certs += 1.0
            elif "kcna" in rc_lower:
                if any("kcna" in cn for cn in cand_active_names):
                    matched_certs += 1.0
            elif "cka" in rc_lower or "ckad" in rc_lower or "kubernetes" in rc_lower:
                if any("kcna" in cn or "kubernetes" in cn for cn in cand_active_names):
                    matched_certs += 0.65
            elif "aws" in rc_lower:
                if any("aws" in cn for cn in cand_active_names):
                    matched_certs += 0.65
            elif "itil" in rc_lower:
                matched_certs += 0.65
            elif "cyberops" in rc_lower or "cbrops" in rc_lower or "cisco" in rc_lower:
                if any("cyberops" in cn or "cbrops" in cn for cn in cand_active_names):
                    matched_certs += 1.0
                elif any("cyberops" in cn or "cbrops" in cn for cn in cand_pursuing_names):
                    matched_certs += 0.50
                else:
                    matched_certs += 0.50
            elif "bachelor" in rc_lower or "degree" in rc_lower or "b.sc" in rc_lower:
                if any("bachelor" in cn or "b.sc" in cn for cn in cand_active_names):
                    matched_certs += 1.0

        ratio = matched_certs / max(1, len(req_certs))
        return min(100.0, round(ratio * 100.0, 2))

    # No specific certs required -> de-compressed baseline 72.0
    return 72.0


# ============================================================================
# 4. Main Evaluator Interface Contract
# ============================================================================

def evaluate_job(candidate: Union[CandidateProfile, Dict[str, Any]], job_text: str) -> MatchResult:
    """
    Evaluates candidate suitability against an arbitrary job description.
    Adheres strictly to PROJECT.md:109-112 interface contract.

    Args:
        candidate: CandidateProfile instance or raw profile dictionary.
        job_text: Unstructured job posting text.

    Returns:
        MatchResult containing overall_score, breakdown, matched/missing skills,
        target_role, and rationale string.
    """
    # Defensive input handling: convert raw dict to CandidateProfile if needed
    if isinstance(candidate, dict):
        profile = load_profile_from_dict(candidate)
    elif isinstance(candidate, CandidateProfile):
        profile = candidate
    else:
        profile = CandidateProfile()

    # Edge case 1: Empty JD
    if not job_text or not job_text.strip():
        return MatchResult(
            overall_score=0.0,
            breakdown={"skills": 0.0, "title": 0.0, "metrics": 0.0, "mobility": 0.0, "certs": 0.0},
            matched_skills=[],
            missing_skills=[],
            target_role="Dev(Sec)Ops Engineer",
            rationale="Empty Job Description: Unable to evaluate zero-length input. Score is 0.0%.",
        )

    # Edge case 2: Irrelevant non-technical job (e.g. Pastry Chef)
    if _is_irrelevant_job(job_text):
        return MatchResult(
            overall_score=0.0,
            breakdown={"skills": 0.0, "title": 0.0, "metrics": 0.0, "mobility": 0.0, "certs": 0.0},
            matched_skills=[],
            missing_skills=[],
            target_role="Dev(Sec)Ops Engineer",
            rationale="Do Not Apply: Unrelated non-technical domain (Pastry/Culinary). Match score is 0.0%.",
        )

    # Step 1: Detect target role and extract keywords
    job_title, _, _ = _extract_job_header(job_text)
    target_role = detect_target_role(job_title)
    jd_keywords = extract_keywords(job_text)
    # Step 2: Compute individual dimension scores (0–100)
    skills_score, matched_skills, missing_skills = _score_skills(profile, jd_keywords)
    title_score = _score_title(job_text)
    metrics_score = _score_metrics(job_text)
    mobility_score, has_hard_disqualifier = _score_mobility(job_text)
    certs_score = _score_certs(profile, job_text)

    # Step 3: Compute weighted overall score
    breakdown = {
        "skills": float(skills_score),
        "title": float(title_score),
        "metrics": float(metrics_score),
        "mobility": float(mobility_score),
        "certs": float(certs_score),
    }

    weighted_total = sum(breakdown[dim] * DIMENSION_WEIGHTS[dim] for dim in DIMENSION_WEIGHTS)

    if title_score < 70.0:
        weighted_total = 0.0

    # If job has an explicit disqualification (e.g. US Only, Clearance), cap overall score below 70.0
    if has_hard_disqualifier:
        weighted_total = min(65.0, weighted_total)

    overall_score = round(min(100.0, max(0.0, weighted_total)), 2)

    # Step 4: Formulate action recommendation and rationale string
    if title_score < 70.0:
        recommendation = "Do Not Apply"
        detail = "The posting title does not match the candidate's configured technical role families."
    elif overall_score >= 80.0:
        recommendation = "Strong Apply"
        detail = "High alignment across core competencies, verified enterprise SLAs, and mobility criteria."
    elif overall_score >= 70.0:
        recommendation = "Apply"
        detail = "Solid alignment with target role requirements; minor technical gaps noted."
    elif overall_score >= 50.0:
        recommendation = "Marginal Match"
        detail = "Moderate alignment; candidate has applicable baseline skills but lacks specific tools."
    else:
        recommendation = "Do Not Apply"
        detail = "Low match: significant divergence in technical skills, role scope, or eligibility."

    rationale = f"{recommendation} (Match Score: {overall_score}%): {detail} [Target Role: {target_role}]"

    return MatchResult(
        overall_score=overall_score,
        breakdown=breakdown,
        matched_skills=matched_skills,
        missing_skills=missing_skills,
        target_role=target_role,
        rationale=rationale,
    )
