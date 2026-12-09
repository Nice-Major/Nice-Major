"""
Declarative Role Base Templates Resolver & Grounded Competency Pruner.
Module: tailoring.role_templates
Goals: G3 (Researched Role Base Templates & Grounded Tailoring), G5 (Clean Executive CVs)

Loads version-controlled, SSOT-grounded JSON templates from `data/templates/roles/`
(manifest + 8 commercial/master tracks + ai_fellow) while strictly isolating non-John
synthetic unit-test fixtures (e.g., Taylor Example) unless an explicit `template_id`
is requested.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ingestion.models import CandidateProfile, Certification
from ingestion.text_utils import extract_clean_words, sanitize_ligatures

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES_DIR = PROJECT_ROOT / "data" / "templates" / "roles"
DEFAULT_MANIFEST_PATH = DEFAULT_TEMPLATES_DIR / "manifest.json"

_DEFAULT_PURSUING_BLOCKLIST: Tuple[str, ...] = (
    "wireshark",
    "tcpdump",
    "netflow",
    "edr",
    "mitre att&ck",
    "siem",
    "ids/ips",
    "nist sp 800-61",
    "cyber kill chain",
    "soc alert triage",
)


def _normalize_title_key(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", (value or "").strip().lower())
    return cleaned


def _normalize_alnum_key(value: str) -> str:
    cleaned = re.sub(r"[()]+", "", (value or "").strip().lower())
    cleaned = re.sub(r"\s*/\s*", "/", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def load_manifest(templates_dir: Path = DEFAULT_TEMPLATES_DIR) -> Dict[str, Any]:
    """Loads `data/templates/roles/manifest.json`."""
    manifest_path = Path(templates_dir) / "manifest.json"
    if not manifest_path.is_file():
        return {}
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def load_template_by_id(
    template_id: str,
    templates_dir: Path = DEFAULT_TEMPLATES_DIR,
) -> Optional[Dict[str, Any]]:
    """Loads a single declarative role template JSON by its template_id."""
    if not template_id or not str(template_id).strip():
        return None
    norm_id = str(template_id).strip().lower()
    if norm_id.endswith(".json"):
        norm_id = norm_id[:-5]

    base_dir = Path(templates_dir)
    manifest = load_manifest(base_dir)
    templates_meta = manifest.get("templates") or {}
    if norm_id in templates_meta and isinstance(templates_meta[norm_id], dict):
        filename = str(templates_meta[norm_id].get("file") or f"{norm_id}.json")
        candidate_path = base_dir / filename
    else:
        candidate_path = base_dir / f"{norm_id}.json"

    if not candidate_path.is_file():
        return None

    data = json.loads(candidate_path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data.setdefault("template_id", norm_id)
        return data
    return None


def list_role_templates(templates_dir: Path = DEFAULT_TEMPLATES_DIR) -> Dict[str, Dict[str, Any]]:
    """Loads all role template JSONs indexed by template_id."""
    base_dir = Path(templates_dir)
    result: Dict[str, Dict[str, Any]] = {}
    if not base_dir.is_dir():
        return result
    for path in sorted(base_dir.glob("*.json")):
        if path.name == "manifest.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                tid = str(data.get("template_id") or path.stem)
                result[tid] = data
        except (OSError, ValueError):
            continue
    return result


def should_apply_role_template(
    profile: CandidateProfile,
    template_id: Optional[str] = None,
) -> bool:
    """
    Returns True ONLY when the candidate matches John's SSOT (`"aniekwe"` in full_name)
    OR an explicit `template_id` is passed.

    Guarantees synthetic non-John test fixtures (e.g. `Taylor Example`) NEVER inherit
    John's researched role templates.
    """
    if template_id is not None and str(template_id).strip():
        return True
    full_name = ""
    if profile is not None:
        if getattr(profile, "candidate", None) is not None:
            full_name = str(profile.candidate.full_name or "")
        elif hasattr(profile, "full_name"):
            full_name = str(profile.full_name or "")
    return "aniekwe" in full_name.lower()


def resolve_role_template(
    target_role: str = "",
    template_id: Optional[str] = None,
    templates_dir: Path = DEFAULT_TEMPLATES_DIR,
) -> Optional[Dict[str, Any]]:
    """
    Resolves a role template JSON dict from either an explicit `template_id`
    or a `target_role` title via `manifest.json` exact-title & keyword rules.
    """
    base_dir = Path(templates_dir)
    if template_id is not None and str(template_id).strip():
        return load_template_by_id(str(template_id).strip(), templates_dir=base_dir)

    manifest = load_manifest(base_dir)
    if not manifest:
        return None

    raw_role = (target_role or "").strip()
    if not raw_role:
        master_id = str(manifest.get("master_template") or "master_cv")
        return load_template_by_id(master_id, templates_dir=base_dir)

    # 0. Direct template_id passed in target_role (e.g., "devops_core", "ai_fellow")
    templates_map = manifest.get("templates") or {}
    norm_exact = _normalize_title_key(raw_role)
    if norm_exact in templates_map:
        return load_template_by_id(norm_exact, templates_dir=base_dir)

    # 1. Exact title match in manifest.title_to_template
    title_map = manifest.get("title_to_template") or {}
    if norm_exact in title_map:
        return load_template_by_id(str(title_map[norm_exact]), templates_dir=base_dir)

    # 2. Normalized punctuation/parentheses match (e.g. "Dev(Sec)Ops Engineer" -> "devsecops engineer")
    norm_alnum = _normalize_alnum_key(raw_role)
    for k, tid in title_map.items():
        if _normalize_alnum_key(k) == norm_alnum:
            return load_template_by_id(str(tid), templates_dir=base_dir)

    # 3. Ordered keyword rules (most specific first)
    for rule in manifest.get("keyword_rules") or []:
        if not isinstance(rule, dict):
            continue
        keywords = rule.get("keywords") or []
        tid = str(rule.get("template_id") or "").strip()
        if not tid:
            continue
        for kw in keywords:
            kw_low = str(kw).lower().strip()
            if not kw_low:
                continue
            if " " in kw_low or "/" in kw_low or "(" in kw_low:
                if kw_low in norm_exact or kw_low in norm_alnum:
                    return load_template_by_id(tid, templates_dir=base_dir)
            else:
                if re.search(rf"(?<!\w){re.escape(kw_low)}(?!\w)", norm_exact):
                    return load_template_by_id(tid, templates_dir=base_dir)

    # 4. Fallback default template
    default_id = str(manifest.get("default_template") or "devops_core")
    return load_template_by_id(default_id, templates_dir=base_dir)


def _count_competency_words(rows: Sequence[Tuple[str, Sequence[str]]]) -> int:
    total = 0
    for _cat, items in rows:
        for item in items:
            total += len(str(item).split())
    return total


def _extract_verified_jd_skills(
    profile: CandidateProfile,
    job_text: str,
    existing_lower_corpus: str,
    max_skills: int = 4,
) -> List[str]:
    """
    Extracts up to `max_skills` concise, verified skills from `profile.get_skills_flat()`
    that match `job_text` and are not already present in the template's `pruned_skills`.
    Excludes any pursuing-only skills.
    """
    if not job_text or not job_text.strip():
        return []

    jd_clean = sanitize_ligatures(job_text).lower()
    jd_words = set(extract_clean_words(jd_clean))
    if not jd_words:
        return []

    pursuing_set = {s.lower() for s in _DEFAULT_PURSUING_BLOCKLIST}
    profile_pursuing = getattr(profile, "pursuing_skills", None)
    if isinstance(profile_pursuing, (list, tuple)):
        pursuing_set.update(str(s).lower() for s in profile_pursuing if str(s).strip())

    generic_tokens = {
        "cloud", "platform", "platforms", "system", "systems", "service", "services",
        "management", "enterprise", "production", "operations", "operational",
        "engineering", "architecture", "administration", "support", "deployment",
        "integration", "automation", "frameworks", "workflows", "lifecycle", "controls",
        "security", "monitoring", "access", "performance", "compliance", "solutions",
    }

    extras: List[str] = []
    seen: Set[str] = set()

    for raw_skill in profile.get_skills_flat():
        skill_str = str(raw_skill).strip()
        if not skill_str:
            continue
        skill_low = skill_str.lower()
        if any(p in skill_low for p in pursuing_set):
            continue

        # Check concise head token and individual parenthetical tokens
        candidates: List[str] = []
        head = re.split(r"\s*[\(\[]", skill_str, maxsplit=1)[0].strip().rstrip(",;:")
        if head and 2 <= len(head) <= 42:
            candidates.append(head)
        # Also inspect comma-separated technologies inside parentheses (e.g., AWS (EC2, VPC, ...))
        for paren_match in re.findall(r"\(([^)]+)\)", skill_str):
            for part in paren_match.split(","):
                tok = part.strip()
                if 2 <= len(tok) <= 32:
                    candidates.append(tok)

        for cand in candidates:
            cand_low = cand.lower()
            if any(p in cand_low for p in pursuing_set):
                continue
            if cand_low in seen or cand_low in existing_lower_corpus:
                continue
            # Require genuine match in JD
            matched = False
            if " " in cand_low or "/" in cand_low:
                matched = cand_low in jd_clean
            else:
                if cand_low not in generic_tokens and len(cand_low) >= 2:
                    matched = bool(re.search(rf"(?<!\w){re.escape(cand_low)}(?!\w)", jd_clean))
            if matched:
                seen.add(cand_low)
                extras.append(cand)
                if len(extras) >= max_skills:
                    return extras

    return extras


def build_pruned_competencies(
    profile: CandidateProfile,
    template: Dict[str, Any],
    job_text: str = "",
    max_extra_jd_skills: int = 4,
    max_words: int = 135,
) -> List[Tuple[str, List[str]]]:
    """
    Builds executive, pruned Core Competencies from `template["pruned_skills"]`
    (~80-120 words base) plus up to 4 verified JD-matched skills from `profile`,
    hard-capped at `max_words` (~135 words) so 9.8pt/1.42 A4 CVs stay <= 2 pages.
    """
    pruned_map = template.get("pruned_skills")
    if not isinstance(pruned_map, dict) or not pruned_map:
        return []

    order = list(template.get("skill_category_order") or [])
    for k in pruned_map.keys():
        if k not in order:
            order.append(k)

    jd_clean = sanitize_ligatures(job_text or "").lower()
    rows: List[Tuple[str, List[str]]] = []

    for cat in order:
        raw_items = pruned_map.get(cat)
        if not isinstance(raw_items, list) or not raw_items:
            continue
        items = [str(it).strip() for it in raw_items if str(it).strip()]
        if jd_clean and len(items) > 1:
            # Place JD-matched items first within each category while preserving order
            scored: List[Tuple[int, int, str]] = []
            for idx, it in enumerate(items):
                it_low = it.lower()
                tokens = [t for t in re.split(r"[\s/,&()\-]+", it_low) if len(t) >= 3]
                hits = sum(1 for t in tokens if re.search(rf"(?<!\w){re.escape(t)}(?!\w)", jd_clean))
                scored.append((hits, -idx, it))
            scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
            items = [t[2] for t in scored]
        rows.append((str(cat), items))

    # Pull up to 4 additional verified JD-matched skills within the word budget
    if job_text and job_text.strip() and rows:
        existing_corpus = " ".join(it.lower() for _, items in rows for it in items)
        extra_skills = _extract_verified_jd_skills(
            profile,
            job_text,
            existing_lower_corpus=existing_corpus,
            max_skills=max_extra_jd_skills,
        )
        current_words = _count_competency_words(rows)
        added: List[str] = []
        for sk in extra_skills:
            sk_words = len(sk.split())
            if current_words + sk_words <= max_words:
                added.append(sk)
                current_words += sk_words
        if added:
            # Append to the most relevant first category cleanly
            first_cat, first_items = rows[0]
            rows[0] = (first_cat, first_items + added)

    return rows


def order_certifications_for_template(
    certifications: Sequence[Certification],
    template: Dict[str, Any],
) -> List[Certification]:
    """
    Orders certifications by `template["certification_priority"]` and optionally
    excludes expired certifications when `exclude_expired_certifications` is True.
    Preserves custom/unlisted certifications cleanly.
    """
    exclude_expired = bool(template.get("exclude_expired_certifications", True))
    priority_list = [str(p).strip().lower() for p in (template.get("certification_priority") or [])]

    filtered: List[Certification] = []
    for cert in certifications:
        if exclude_expired and str(cert.status or "").strip().lower().startswith("expired"):
            continue
        filtered.append(cert)

    if not priority_list:
        return filtered

    def _rank(item: Tuple[int, Certification]) -> Tuple[int, int]:
        idx, cert = item
        cname = (cert.name or "").strip().lower()
        for p_idx, p_name in enumerate(priority_list):
            if p_name == cname or p_name in cname or cname in p_name:
                return (p_idx, idx)
        return (len(priority_list) + idx, idx)

    return [cert for _, cert in sorted(enumerate(filtered), key=_rank)]


def _safe_replace_placeholders(text: str, mapping: Dict[str, str]) -> str:
    """Replaces `{key}` placeholders safely without raising on braces in company names."""
    out = text
    for k, v in mapping.items():
        out = out.replace("{" + k + "}", v)
    return out


def render_blueprint_paragraphs(
    template: Dict[str, Any],
    company_name: str = "",
    target_role: str = "",
    tone: str = "professional",
    matched_skills: Optional[Sequence[str]] = None,
) -> List[str]:
    """
    Renders the 4 crisp human-grade paragraphs from `template["cover_letter_blueprint"]`,
    adapting placeholders safely and adjusting tone framing without raw bullet stitching.
    """
    blueprint = template.get("cover_letter_blueprint")
    if not isinstance(blueprint, dict):
        return []

    raw_paras = blueprint.get("paragraphs")
    para_list: List[str] = []
    if isinstance(raw_paras, list):
        para_list = [str(p).strip() for p in raw_paras if str(p).strip()]
    elif isinstance(raw_paras, dict):
        para_list = [str(p).strip() for p in raw_paras.values() if str(p).strip()]

    if not para_list:
        return []

    clean_company = (company_name or "").strip() or "your organization"
    clean_role = (target_role or "").strip() or str(template.get("display_name") or "Cloud & DevOps Engineer")

    mapping = {
        "company": clean_company,
        "organization": clean_company,
        "target_role": clean_role,
        "fellowship_title": clean_role,
    }

    rendered = [_safe_replace_placeholders(p, mapping) for p in para_list]

    # Subtle tone adaptation on the opening sentence without breaking factual grounding
    if rendered and tone == "executive":
        rendered[0] = re.sub(
            r"^I am writing to apply for\b",
            "I am pleased to submit my application for",
            rendered[0],
        )
    elif rendered and tone == "results_oriented":
        rendered[0] = re.sub(
            r"^I am writing to apply for\b",
            "I am applying with a focus on measurable operational outcomes for",
            rendered[0],
        )
    elif rendered and tone == "technical" and matched_skills:
        # Keep technical tone crisp and natural without tacking on awkward lists
        rendered[0] = re.sub(
            r"^I am writing to apply for\b",
            "I am writing to apply with hands-on production engineering experience for",
            rendered[0],
        )

    return rendered
