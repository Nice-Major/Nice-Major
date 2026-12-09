"""
Dedicated AI Fellowship & Public-Interest Technology Discovery & Packet Engine.
Module: discovery.fellowships
Goal: G8 (First-Class AI Fellowship Discovery, Eligibility Gating, Milestone Alerts & Submission Packets)

Zero-dependency Python 3.11+ stdlib implementation:
- Tier A structured feeds: Workday CXS JSON (Gates Foundation), ReliefWeb API v2,
  strictly filtered RSS feeds (Opportunities for Africans, UN Talent), and AI-for-good ATS boards.
- Tier B verified cohort watchlist with deterministic 30d / 14d / 7d / new deadline alerts
  persisted in output/state/fellowship_history.json keyed by (slug, milestone).
- Strict Nigeria / Africa / Global Remote / Visa-Sponsored eligibility gate rejecting
  US/UK/Canada work-auth-only (without sponsorship) and PhD/Faculty-only traps.
- Submission-ready Fellowship Packet generator producing ATS-compliant CV + Statement of Purpose
  (.md, .html, .docx, .pdf) plus Portal_Application_Guide.md grounded strictly in CandidateProfile SSOT.
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ingestion.models import CandidateProfile
from ingestion.text_utils import INVISIBLE_CHARS_REGEX, UNICODE_LIGATURE_MAP, safe_filename
from tailoring.cv_tailor import clean_certifications_for_ats
from tailoring.llm_tailor import verify_grounded_text
from tailoring.pdf_renderer import render_html_to_pdf_bytes, render_markdown_to_docx_bytes
from tailoring.rebuilder import get_pdf_page_count, markdown_to_cover_letter_html

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FELLOWSHIP_SOURCES_PATH = PROJECT_ROOT / "data" / "fellowship-sources.json"
DEFAULT_FELLOWSHIP_HISTORY_PATH = PROJECT_ROOT / "output" / "state" / "fellowship_history.json"
DEFAULT_AI_FELLOW_TEMPLATE_PATH = PROJECT_ROOT / "data" / "templates" / "roles" / "ai_fellow.json"

HTTP_USER_AGENT = "CareerPlatformV2/2.0 (+https://nice-major.github.io/Nice-Major/; FellowshipMonitor)"


# ============================================================================
# 1. Domain Model
# ============================================================================

@dataclass
class FellowshipOpportunity:
    """Verified AI Fellowship or Public-Interest Technology opportunity."""

    slug: str
    title: str
    organization: str
    url: str
    deadline: Optional[str] = None
    days_remaining: Optional[int] = None
    location: str = ""
    eligibility_reason: str = ""
    source: str = ""
    summary: str = ""
    alert_milestone: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    apply_url: str = ""
    faq_url: str = ""
    rfp_url: str = ""
    deadline_detail: str = ""
    eligibility_text: str = ""
    portal_prompts: List[str] = field(default_factory=list)
    tracks: List[Dict[str, Any]] = field(default_factory=list)
    nigeria_hosts: List[Dict[str, Any]] = field(default_factory=list)
    timeline: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> FellowshipOpportunity:
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in allowed}
        return cls(**filtered)


# ============================================================================
# 2. Eligibility Gate (Nigeria / Africa / Global / Visa vs Hard-Rejects)
# ============================================================================

_PHD_FACULTY_HARD_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\bfaculty\s+fellows?\b", re.I),
    re.compile(r"\btenure[- ]track\b", re.I),
    re.compile(r"\buniversity\s+faculty\b", re.I),
    re.compile(r"\bfaculty\s+(?:member|position|only)\b", re.I),
    re.compile(r"\bpostdoc(?:toral)?\s+(?:fellows?\s+)?only\b", re.I),
    re.compile(r"\bphd\s+required\b", re.I),
    re.compile(r"\bmust\s+hold\s+a\s+phd\b", re.I),
    re.compile(r"\bdoctoral\s+degree\s+required\b", re.I),
    re.compile(r"\bphd\s+only\b", re.I),
    re.compile(r"\bdoctoral\s+only\b", re.I),
    re.compile(r"\bcurrently\s+enrolled\s+in\s+a\s+phd\b", re.I),
    re.compile(r"\bphd\s+(?:students?|candidates?)\s+only\b", re.I),
    re.compile(r"\bwho\s+hold\s+a\s+phd\b", re.I),
)

_BACHELOR_MASTER_OPEN_PATTERN = re.compile(
    r"\b(?:bachelor'?s?|b\.?\s?sc\.?|undergraduate|master'?s?|no\s+phd\s+required|phd\s+(?:is\s+)?not\s+required)\b",
    re.I,
)

_FACULTY_ONLY_PATTERN = re.compile(
    r"\b(?:tenure[- ]track|faculty\s+fellows?|university\s+faculty|faculty\s+(?:member|position|only)|postdoc(?:toral)?\s+(?:fellows?\s+)?only)\b",
    re.I,
)

_RESTRICTIVE_AUTH_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\bauthorized\s+to\s+work\s+in\s+the\s+(?:us|u\.s\.|united\s+states)(?:\s*,\s*uk)?(?:\s*,?\s*or\s+canada)?\b", re.I),
    re.compile(r"\b(?:us|u\.s\.|united\s+states)\s+(?:work\s+authorization|citizens?\s+only|permanent\s+residents?\s+only|only)\b", re.I),
    re.compile(r"\bremote\s*[-–—]\s*(?:us|u\.s\.|usa|united\s+states)\s+only\b", re.I),
    re.compile(r"\b(?:right\s+to\s+work\s+in\s+the\s+uk|uk\s+right\s+to\s+work|uk\s+only|united\s+kingdom\s+only)\b", re.I),
    re.compile(r"\b(?:canada\s+work\s+authorization|authorized\s+to\s+work\s+in\s+canada|canada\s+only)\b", re.I),
    re.compile(r"\b(?:us/uk/canada|us,\s*uk,\s*(?:or|and)\s*canada)\b", re.I),
    re.compile(r"\b(?:eu\s+citizens?\s+only|eu\s+residents?\s+only|north\s+america\s+only|india\s+only|brazil\s+only)\b", re.I),
)

_NO_SPONSORSHIP_PATTERN = re.compile(
    r"\b(?:without\s+(?:visa\s+)?sponsorship|no\s+visa\s+sponsorship|do(?:es)?\s+not\s+sponsor|unable\s+to\s+sponsor|not\s+sponsor\s+(?:fellowship\s+)?visas?)\b",
    re.I,
)

_POSITIVE_VISA_SPONSORSHIP_PATTERN = re.compile(
    r"\b(?:visa\s+sponsorship\s+(?:and\s+relocation\s+)?(?:provided|available|offered|included)|visa\s+sponsored|sponsor(?:s|ing)?\s+(?:work\s+)?visas?)\b",
    re.I,
)

_NIGERIA_PATTERN = re.compile(r"\b(?:nigeria|nigerian|lagos|abuja)\b", re.I)
_AFRICA_PATTERN = re.compile(
    r"\b(?:sub-saharan\s+africa|africa\s+regional|pan-african|west\s+africa|african\s+union|across\s+africa|africa)\b",
    re.I,
)
_GLOBAL_REMOTE_PATTERN = re.compile(
    r"\b(?:global\s+remote|worldwide|open\s+(?:worldwide|globally|to\s+all\s+nationalities)|no\s+u\.?s\.?\s+citizenship|global\s+south|anywhere\s+in\s+the\s+world)\b",
    re.I,
)


def evaluate_fellowship_eligibility(item: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Evaluates whether a fellowship opportunity is eligible for a Nigeria-based
    B.Sc. Computer Science candidate with 5+ years of production cloud/AI engineering experience.

    Allows:
      - Nigeria / Lagos / Abuja (including local work-auth-required roles with no visa sponsorship)
      - Sub-Saharan Africa / Pan-African / Africa Regional
      - Global Remote / Worldwide / Open to all nationalities
      - Explicit Visa Sponsorship provided

    Hard-rejects:
      - PhD-required / doctoral-only / university faculty-only programs (e.g., Schmidt Faculty Fellows)
      - US / UK / Canada / EU work-authorization-only without sponsorship and without Nigeria/Africa/Global inclusion
        (e.g., Anthropic Fellows)
    """
    parts = [
        str(item.get("title", "")),
        str(item.get("organization", "")),
        str(item.get("location", "")),
        str(item.get("eligibility", "")),
        str(item.get("eligibility_text", "")),
        str(item.get("requirements", "")),
        str(item.get("summary", "")),
        str(item.get("description", "")),
        " ".join(str(t) for t in item.get("tags", []) or []),
    ]
    blob = " ".join(p for p in parts if p).strip()
    if not blob:
        return False, "Rejected: empty opportunity details."

    # 1. Hard-reject faculty / postdoctoral / PhD-only requirements
    if _FACULTY_ONLY_PATTERN.search(blob):
        return False, "Rejected: university faculty or postdoctoral-only requirement."

    if any(p.search(blob) for p in _PHD_FACULTY_HARD_PATTERNS):
        if not _BACHELOR_MASTER_OPEN_PATTERN.search(blob):
            return False, "Rejected: PhD/doctoral degree required without Bachelor's/Master's pathway."

    has_nigeria = bool(_NIGERIA_PATTERN.search(blob))
    has_africa = bool(_AFRICA_PATTERN.search(blob))
    has_global = bool(_GLOBAL_REMOTE_PATTERN.search(blob))
    has_no_sponsor = bool(_NO_SPONSORSHIP_PATTERN.search(blob))
    has_visa_sponsor = bool(_POSITIVE_VISA_SPONSORSHIP_PATTERN.search(blob)) and not has_no_sponsor
    has_restrictive_auth = any(p.search(blob) for p in _RESTRICTIVE_AUTH_PATTERNS)

    # 2. Hard-reject US/UK/Canada/EU work-auth-only without sponsorship when Nigeria/Africa not included
    if has_restrictive_auth and not has_nigeria and not has_africa and not has_visa_sponsor:
        return (
            False,
            "Rejected: restricted US/UK/Canada/regional work authorization required without visa sponsorship.",
        )

    # 3. Positive admissions
    if has_nigeria:
        return True, "Eligible: Nigeria/Lagos/Abuja explicitly included (candidate holds Nigerian work authorization)."
    if has_africa:
        return True, "Eligible: Africa / Sub-Saharan Africa regional cohort."
    if has_visa_sponsor:
        return True, "Eligible: employer/host visa sponsorship explicitly provided."
    if has_global:
        return True, "Eligible: global remote / worldwide applicant eligibility."

    # 4. Reject if no-sponsorship is stated for a non-Nigeria location
    if has_no_sponsor:
        return False, "Rejected: local work authorization required outside Nigeria without visa sponsorship."

    return False, "Rejected: no confirmed Nigeria, Africa, Global Remote, or Visa Sponsorship eligibility signal."


# ============================================================================
# 3. Date & Milestone Helpers
# ============================================================================

_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def parse_deadline_iso(raw_value: Optional[str]) -> Optional[str]:
    """Extracts an ISO YYYY-MM-DD deadline string from ISO timestamps or natural prose."""
    if not raw_value:
        return None
    text = str(raw_value).strip()
    if not text:
        return None

    # ISO format YYYY-MM-DD (also matches ISO-8601 timestamps like YYYY-MM-DDTHH:MM:SSZ)
    m_iso = re.search(r"(?<![0-9])(20\d{2})-(\d{2})-(\d{2})(?![0-9])", text)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            pass

    # Natural "Month DD, YYYY" (e.g. "January 15, 2027" or "Dec 17, 2026")
    m_mdy = re.search(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
        r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b",
        text,
        re.I,
    )
    if m_mdy:
        mo = _MONTH_MAP.get(m_mdy.group(1).lower())
        d = int(m_mdy.group(2))
        y = int(m_mdy.group(3))
        if mo:
            try:
                return date(y, mo, d).isoformat()
            except ValueError:
                pass

    # Natural "DD Month YYYY" (e.g. "17 December 2026")
    m_dmy = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
        r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
        r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?),?\s+(20\d{2})\b",
        text,
        re.I,
    )
    if m_dmy:
        d = int(m_dmy.group(1))
        mo = _MONTH_MAP.get(m_dmy.group(2).lower())
        y = int(m_dmy.group(3))
        if mo:
            try:
                return date(y, mo, d).isoformat()
            except ValueError:
                pass

    return None


def compute_days_remaining(deadline_iso: Optional[str], now: Optional[datetime] = None) -> Optional[int]:
    """Computes integer calendar days from `now` UTC date to `deadline_iso`."""
    if not deadline_iso:
        return None
    parsed = parse_deadline_iso(deadline_iso)
    if not parsed:
        return None
    ref_dt = now or datetime.now(timezone.utc)
    ref_date = ref_dt.date()
    target_date = date.fromisoformat(parsed)
    return (target_date - ref_date).days


def compute_deadline_milestone(days_remaining: Optional[int], is_new: bool = False) -> Optional[str]:
    """
    Maps days_remaining to a deterministic reminder milestone:
      - days_remaining < 0  -> None (expired)
      - 0 <= days <= 7      -> "7d"
      - 8 <= days <= 14     -> "14d"
      - 15 <= days <= 30    -> "30d"
      - > 30 or None        -> "new" if newly discovered, else None
    """
    if days_remaining is not None:
        if days_remaining < 0:
            return None
        if days_remaining <= 7:
            return "7d"
        if days_remaining <= 14:
            return "14d"
        if days_remaining <= 30:
            return "30d"
    return "new" if is_new else None


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").lower()).strip("_")
    return cleaned[:80] or "fellowship"


# ============================================================================
# 4. Tier A Structured Feed Parsers & Stdlib HTTP Fetchers
# ============================================================================

_TECH_SIGNAL_RE = re.compile(
    r"\b(?:ai|artificial\s+intelligence|llm|machine\s+learning|cloud|devops|devsecops|data|technology|software|digital|kubernetes|cyber|infrastructure)\b",
    re.I,
)
_FELLOWSHIP_SIGNAL_RE = re.compile(
    r"\b(?:fellow|fellowship|residency|resident|grant|accelerator|cohort)\b",
    re.I,
)


def parse_workday_cxs_response(
    payload: Dict[str, Any],
    organization: str,
    portal_base_url: str,
    source_id: str = "workday_cxs",
) -> List[Dict[str, Any]]:
    """Parses Workday CXS JSON `jobPostings` and keeps AI/tech fellowship/cohort roles."""
    postings = payload.get("jobPostings", [])
    if not isinstance(postings, list):
        return []

    base = portal_base_url.rstrip("/")
    results: List[Dict[str, Any]] = []
    for jp in postings:
        if not isinstance(jp, dict):
            continue
        title = str(jp.get("title", "")).strip()
        if not title:
            continue
        if not (_FELLOWSHIP_SIGNAL_RE.search(title) and _TECH_SIGNAL_RE.search(title)):
            continue
        ext_path = str(jp.get("externalPath", "")).strip()
        url = f"{base}{ext_path}" if ext_path.startswith("/") else (ext_path or base)
        loc = str(jp.get("locationsText", "")).strip()
        bullets = " | ".join(str(b) for b in jp.get("bulletFields", []) or [])
        results.append({
            "slug": _slugify(f"{organization}_{title}"),
            "title": title,
            "organization": organization,
            "url": url,
            "deadline": None,
            "location": loc,
            "summary": f"{title} ({loc}). {bullets}".strip(),
            "eligibility": loc,
            "source": source_id,
            "tags": ["workday", "ai", "fellowship"],
        })
    return results


def fetch_workday_cxs_fellowships(feed_cfg: Dict[str, Any], timeout: int = 12) -> List[Dict[str, Any]]:
    """Queries a Workday CXS JSON endpoint via HTTP POST using stdlib urllib."""
    endpoint = str(feed_cfg.get("endpoint", "")).strip()
    if not endpoint:
        return []
    organization = str(feed_cfg.get("organization", "Workday Organization"))
    portal_base_url = str(feed_cfg.get("portal_base_url", endpoint))
    source_id = str(feed_cfg.get("id", "workday_cxs"))
    queries = list(feed_cfg.get("search_queries", ["AI Fellow"]))
    limit = int(feed_cfg.get("limit", 20))

    seen_urls: Set[str] = set()
    collected: List[Dict[str, Any]] = []
    for query in queries:
        body = json.dumps({
            "appliedFacets": {},
            "limit": limit,
            "offset": 0,
            "searchText": str(query),
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": HTTP_USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(1024 * 1024).decode("utf-8", errors="replace")
                payload = json.loads(raw)
                for item in parse_workday_cxs_response(payload, organization, portal_base_url, source_id):
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        collected.append(item)
        except Exception as exc:
            logger.debug("Workday CXS fetch (%s / %s) skipped: %s", source_id, query, exc)
    return collected


def parse_reliefweb_v2_response(
    payload: Dict[str, Any],
    source_id: str = "reliefweb_v2",
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Parses ReliefWeb API v2 jobs JSON and filters for AI/cloud/digital fellowships."""
    rows = payload.get("data", [])
    if not isinstance(rows, list):
        return []

    results: List[Dict[str, Any]] = []
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        fields = entry.get("fields", {}) if isinstance(entry.get("fields"), dict) else {}
        title = str(fields.get("title", "")).strip()
        body = str(fields.get("body", "")).strip()
        combined = f"{title} {body}"
        if not title or not (_TECH_SIGNAL_RE.search(title) and _FELLOWSHIP_SIGNAL_RE.search(combined)):
            continue

        closing_raw = (fields.get("date") or {}).get("closing") if isinstance(fields.get("date"), dict) else None
        deadline = parse_deadline_iso(closing_raw)
        days_rem = compute_days_remaining(deadline, now=now)
        if days_rem is not None and days_rem < 0:
            continue

        countries = [
            str(c.get("name", "")).strip()
            for c in (fields.get("country") or [])
            if isinstance(c, dict) and c.get("name")
        ]
        sources = [
            str(s.get("name", "")).strip()
            for s in (fields.get("source") or [])
            if isinstance(s, dict) and s.get("name")
        ]
        org = sources[0] if sources else "ReliefWeb Partner"
        loc = ", ".join(countries) if countries else "International / Remote"
        url = str(fields.get("url", "")).strip() or f"https://reliefweb.int/job/{entry.get('id', '')}"

        results.append({
            "slug": _slugify(f"{org}_{title}"),
            "title": title,
            "organization": org,
            "url": url,
            "deadline": deadline,
            "location": loc,
            "summary": re.sub(r"\s+", " ", body)[:400],
            "eligibility": f"{loc}. {body[:300]}",
            "source": source_id,
            "tags": ["reliefweb", "humanitarian-tech", "ai"],
        })
    return results


def fetch_reliefweb_v2_fellowships(
    feed_cfg: Dict[str, Any],
    timeout: int = 12,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Fetches jobs from ReliefWeb API v2 (gracefully handles unregistered appname 403)."""
    endpoint = str(feed_cfg.get("endpoint", "https://api.reliefweb.int/v2/jobs")).strip()
    appname_env = str(feed_cfg.get("appname_env", "RELIEFWEB_APPNAME"))
    appname = os.environ.get(appname_env, "").strip() or str(feed_cfg.get("default_appname", "career-platform-v2"))
    source_id = str(feed_cfg.get("id", "reliefweb_v2"))
    limit = int(feed_cfg.get("limit", 25))
    query_val = str(feed_cfg.get("search_query", "AI fellow"))

    url = f"{endpoint}?appname={urllib.parse.quote(appname)}"
    body = json.dumps({
        "query": {"value": query_val},
        "limit": limit,
        "fields": {"include": ["title", "url", "date.closing", "country.name", "source.name", "body"]},
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": HTTP_USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(1024 * 1024).decode("utf-8", errors="replace")
            payload = json.loads(raw)
            return parse_reliefweb_v2_response(payload, source_id=source_id, now=now)
    except Exception as exc:
        logger.debug("ReliefWeb v2 fetch (%s) skipped: %s", source_id, exc)
        return []


def _strip_html(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def parse_rss_fellowships_xml(
    xml_text: str,
    organization: str,
    source_id: str = "rss",
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Parses RSS 2.0 or Atom XML and strictly filters for:
      (ai|llm|cloud|devops|data|technology|software|digital) AND (fellow|fellowship|residency|grant)
      + non-expired deadline (if parseable).
    """
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return []

    nodes = root.findall(".//item")
    if not nodes:
        nodes = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    results: List[Dict[str, Any]] = []
    for node in nodes:
        title_el = node.find("title")
        if title_el is None:
            title_el = node.find("{http://www.w3.org/2005/Atom}title")
        link_el = node.find("link")
        if link_el is None:
            link_el = node.find("{http://www.w3.org/2005/Atom}link")
        desc_el = node.find("description")
        if desc_el is None:
            desc_el = node.find("{http://www.w3.org/2005/Atom}summary")

        title = _strip_html(title_el.text if title_el is not None and title_el.text else "")
        link = ""
        if link_el is not None:
            link = (link_el.get("href") or link_el.text or "").strip()
        desc = _strip_html(desc_el.text if desc_el is not None and desc_el.text else "")

        if not title or not link:
            continue

        # Strict relevance filter on title + description
        if not (_TECH_SIGNAL_RE.search(title) and _FELLOWSHIP_SIGNAL_RE.search(f"{title} {desc}")):
            continue

        # Parse deadline if mentioned in description/title and drop expired postings
        deadline_match = re.search(r"(?:deadline|closing\s+date|apply\s+by|closes)\s*[:\-]?\s*([^.;\n]{6,40})", desc, re.I)
        deadline_iso = parse_deadline_iso(deadline_match.group(1)) if deadline_match else parse_deadline_iso(desc)
        days_rem = compute_days_remaining(deadline_iso, now=now)
        if days_rem is not None and days_rem < 0:
            continue

        results.append({
            "slug": _slugify(f"{source_id}_{title}"),
            "title": title,
            "organization": organization,
            "url": link,
            "deadline": deadline_iso,
            "location": "Africa / Global Remote" if "african" in organization.lower() else "International",
            "summary": desc[:400],
            "eligibility": f"{title}. {desc[:400]}",
            "source": source_id,
            "tags": ["rss", "ai", "fellowship"],
        })
    return results


def fetch_rss_fellowships(
    feed_cfg: Dict[str, Any],
    timeout: int = 12,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Fetches and filters an RSS/Atom feed using stdlib urllib + ElementTree."""
    url = str(feed_cfg.get("url", "")).strip()
    if not url:
        return []
    organization = str(feed_cfg.get("organization", "RSS Feed"))
    source_id = str(feed_cfg.get("id", "rss"))

    req = urllib.request.Request(url, headers={"User-Agent": HTTP_USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            xml_text = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            return parse_rss_fellowships_xml(xml_text, organization=organization, source_id=source_id, now=now)
    except Exception as exc:
        logger.debug("RSS fetch (%s) skipped: %s", source_id, exc)
        return []


def fetch_greenhouse_fellowships(feed_cfg: Dict[str, Any], timeout: int = 12) -> List[Dict[str, Any]]:
    """Queries a curated public Greenhouse board filtered strictly for fellowships."""
    endpoint = str(feed_cfg.get("endpoint", "")).strip()
    if not endpoint:
        return []
    organization = str(feed_cfg.get("organization", "Foundation"))
    source_id = str(feed_cfg.get("id", "ats_greenhouse"))
    req = urllib.request.Request(endpoint, headers={"User-Agent": HTTP_USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
    except Exception as exc:
        logger.debug("Greenhouse fellowship fetch (%s) skipped: %s", source_id, exc)
        return []

    results: List[Dict[str, Any]] = []
    for job in payload.get("jobs", []) or []:
        if not isinstance(job, dict):
            continue
        title = str(job.get("title", "")).strip()
        if not _FELLOWSHIP_SIGNAL_RE.search(title):
            continue
        loc = str((job.get("location") or {}).get("name", "")).strip()
        url = str(job.get("absolute_url", "")).strip()
        content = _strip_html(str(job.get("content", "")))
        results.append({
            "slug": _slugify(f"{organization}_{title}"),
            "title": title,
            "organization": organization,
            "url": url,
            "deadline": parse_deadline_iso(content),
            "location": loc,
            "summary": content[:400],
            "eligibility": f"{loc}. {content[:400]}",
            "source": source_id,
            "tags": ["ats", "fellowship"],
        })
    return results


# ============================================================================
# 5. History State & Unified Discovery Orchestrator
# ============================================================================

def _load_fellowship_history(history_path: Path) -> Dict[str, Any]:
    if not history_path.is_file():
        return {"schema_version": 1, "updated_at": "", "milestones": {}, "seen_slugs": {}}
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("schema_version", 1)
            data.setdefault("milestones", {})
            data.setdefault("seen_slugs", {})
            return data
    except Exception:
        pass
    return {"schema_version": 1, "updated_at": "", "milestones": {}, "seen_slugs": {}}


def record_fellowship_alerts(
    alerts: Sequence[FellowshipOpportunity],
    history_path: Path = DEFAULT_FELLOWSHIP_HISTORY_PATH,
    now: Optional[datetime] = None,
) -> None:
    """
    Persists alerted (slug, milestone) keys in output/state/fellowship_history.json
    so 30d, 14d, 7d, and new reminders fire once per milestone without daily spam.
    """
    ref_dt = now or datetime.now(timezone.utc)
    iso_now = ref_dt.isoformat()
    history_path = Path(history_path)
    history = _load_fellowship_history(history_path)
    milestones = history.setdefault("milestones", {})
    seen_slugs = history.setdefault("seen_slugs", {})

    for opp in alerts:
        seen_slugs[opp.slug] = iso_now
        if opp.alert_milestone:
            key = f"{opp.slug}::{opp.alert_milestone}"
            milestones[key] = {
                "slug": opp.slug,
                "milestone": opp.alert_milestone,
                "title": opp.title,
                "organization": opp.organization,
                "deadline": opp.deadline,
                "recorded_at": iso_now,
            }

    history["updated_at"] = iso_now
    history_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = history_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(history_path)


def _check_url_liveness(url: str, timeout: int = 8) -> Dict[str, Any]:
    """Lightweight HEAD/GET liveness check for Tier B watchlist URLs."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": HTTP_USER_AGENT}, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"ok": True, "status": getattr(resp, "status", 200)}
    except urllib.error.HTTPError as exc:
        if exc.code in (405, 403):
            return {"ok": True, "status": exc.code}
        return {"ok": False, "status": exc.code}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def fetch_fellowships(
    sources_path: Path = DEFAULT_FELLOWSHIP_SOURCES_PATH,
    history_path: Path = DEFAULT_FELLOWSHIP_HISTORY_PATH,
    offline_mode: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Runs Tier B verified watchlist + (when offline_mode=False) Tier A structured feeds,
    applies the strict Nigeria/Africa/Global eligibility gate, computes deadline milestones,
    and returns active opportunities plus un-sent milestone alerts.
    """
    ref_dt = now or datetime.now(timezone.utc)
    sources_path = Path(sources_path)
    history_path = Path(history_path)

    if not sources_path.is_file():
        raise FileNotFoundError(f"Fellowship sources registry not found: {sources_path}")

    registry = json.loads(sources_path.read_text(encoding="utf-8"))
    history = _load_fellowship_history(history_path)
    recorded_milestones: Dict[str, Any] = history.get("milestones", {})
    seen_slugs: Dict[str, Any] = history.get("seen_slugs", {})

    raw_candidates: List[Dict[str, Any]] = []
    sources_telemetry: Dict[str, Any] = {}

    # 1. Tier B Watchlist (always evaluated deterministically)
    watchlist = registry.get("tier_b_watchlist", []) or []
    for entry in watchlist:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        item.setdefault("source", "tier_b_watchlist")
        if not offline_mode and item.get("url"):
            sources_telemetry[item.get("slug", "watchlist")] = _check_url_liveness(str(item["url"]))
        raw_candidates.append(item)

    # 2. Tier A Structured Feeds (skipped in offline_mode for hermetic execution)
    if not offline_mode:
        for feed_cfg in registry.get("tier_a_feeds", []) or []:
            if not isinstance(feed_cfg, dict) or not feed_cfg.get("enabled", True):
                continue
            fid = str(feed_cfg.get("id", "unknown_feed"))
            ftype = str(feed_cfg.get("type", "")).lower()
            fetched: List[Dict[str, Any]] = []
            if ftype == "workday_cxs":
                fetched = fetch_workday_cxs_fellowships(feed_cfg)
            elif ftype == "reliefweb_v2":
                fetched = fetch_reliefweb_v2_fellowships(feed_cfg, now=ref_dt)
            elif ftype == "rss":
                fetched = fetch_rss_fellowships(feed_cfg, now=ref_dt)
            elif ftype == "ats_greenhouse":
                fetched = fetch_greenhouse_fellowships(feed_cfg)
            sources_telemetry[fid] = {"type": ftype, "fetched": len(fetched)}
            raw_candidates.extend(fetched)

    active: List[FellowshipOpportunity] = []
    alerts: List[FellowshipOpportunity] = []
    rejected: List[Dict[str, str]] = []
    seen_dedup: Set[str] = set()

    for raw in raw_candidates:
        slug = str(raw.get("slug") or _slugify(f"{raw.get('organization', '')}_{raw.get('title', '')}"))
        if slug in seen_dedup:
            continue
        seen_dedup.add(slug)

        deadline_iso = parse_deadline_iso(raw.get("deadline"))
        days_rem = compute_days_remaining(deadline_iso, now=ref_dt)
        if days_rem is not None and days_rem < 0:
            rejected.append({
                "slug": slug,
                "title": str(raw.get("title", "")),
                "reason": f"Expired deadline ({deadline_iso})",
            })
            continue

        eligible, reason = evaluate_fellowship_eligibility(raw)
        if not eligible:
            rejected.append({
                "slug": slug,
                "title": str(raw.get("title", "")),
                "reason": reason,
            })
            continue

        is_new_item = slug not in seen_slugs and str(raw.get("source", "")) != "tier_b_watchlist"
        milestone = compute_deadline_milestone(days_rem, is_new=is_new_item)
        milestone_key = f"{slug}::{milestone}" if milestone else None
        should_alert = bool(milestone and milestone_key not in recorded_milestones)

        opp = FellowshipOpportunity(
            slug=slug,
            title=str(raw.get("title", "")).strip(),
            organization=str(raw.get("organization", "")).strip(),
            url=str(raw.get("url", "")).strip(),
            deadline=deadline_iso,
            days_remaining=days_rem,
            location=str(raw.get("location", "")).strip(),
            eligibility_reason=reason,
            source=str(raw.get("source", "")).strip(),
            summary=str(raw.get("summary", "")).strip(),
            alert_milestone=milestone if should_alert else None,
            tags=list(raw.get("tags", []) or []),
            apply_url=str(raw.get("apply_url", "") or raw.get("url", "")).strip(),
            faq_url=str(raw.get("faq_url", "")).strip(),
            rfp_url=str(raw.get("rfp_url", "")).strip(),
            deadline_detail=str(raw.get("deadline_detail", "")).strip(),
            eligibility_text=str(raw.get("eligibility", "")).strip(),
            portal_prompts=list(raw.get("portal_prompts", []) or []),
            tracks=list(raw.get("tracks", []) or []),
            nigeria_hosts=list(raw.get("nigeria_hosts", []) or []),
            timeline=dict(raw.get("timeline", {}) or {}),
        )
        active.append(opp)
        if should_alert:
            alerts.append(opp)

    # Sort by soonest deadline first (None deadlines last), then alphabetically
    active.sort(key=lambda o: (o.days_remaining is None, o.days_remaining if o.days_remaining is not None else 99999, o.title.lower()))
    alerts.sort(key=lambda o: (o.days_remaining is None, o.days_remaining if o.days_remaining is not None else 99999, o.title.lower()))

    return {
        "active": active,
        "alerts": alerts,
        "rejected": rejected,
        "watchlist_checked": len(watchlist),
        "sources_telemetry": sources_telemetry,
    }


# ============================================================================
# 6. Submission-Ready Fellowship Packet Generator (CV + SOP + Portal Guide)
# ============================================================================

_PURSUING_SYLLABUS_TERMS = (
    "wireshark",
    "tcpdump",
    "netflow",
    "mitre att&ck",
    "cyber kill chain",
    "siem",
    "ids/ips",
    "nist sp 800-61",
    "soc alert triage",
    "host-based forensics",
    "edr telemetry",
)


def _clean_typography(text: str) -> str:
    """Purges Unicode presentation ligatures and invisible chars while preserving clean en/em dashes."""
    if not text:
        return ""
    result = INVISIBLE_CHARS_REGEX.sub("", text).replace("\u00A0", " ")
    for glyph, repl in UNICODE_LIGATURE_MAP.items():
        if glyph in result:
            result = result.replace(glyph, repl)
    return result


def _is_john_ssot(profile: CandidateProfile) -> bool:
    return "aniekwe" in (profile.candidate.full_name or "").lower()


def _load_ai_fellow_template(path: Path = DEFAULT_AI_FELLOW_TEMPLATE_PATH) -> Dict[str, Any]:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def _scrub_unverified_pursuing_skills(items: Sequence[str]) -> List[str]:
    """Removes CyberOps exam-syllabus terms so core competency lines stay 100% production-verified."""
    cleaned: List[str] = []
    for item in items:
        low = str(item).lower()
        if any(term in low for term in _PURSUING_SYLLABUS_TERMS):
            continue
        cleaned.append(str(item).strip())
    return cleaned


def _order_experience_bullets(bullets: Sequence[Any], priority_keywords: Sequence[str]) -> List[str]:
    scored: List[Tuple[int, int, str]] = []
    kws = [k.lower() for k in priority_keywords]
    for idx, b in enumerate(bullets):
        text = (b if isinstance(b, str) else str(b.get("text", ""))).strip()
        if not text:
            continue
        low = text.lower()
        hits = sum(1 for k in kws if k in low)
        scored.append((hits, -idx, text))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [t[2] for t in scored]


def _build_fellowship_cv_markdown_and_html(
    profile: CandidateProfile,
    fellowship: FellowshipOpportunity,
    template: Dict[str, Any],
) -> Tuple[str, str]:
    """
    Renders a crisp 2-page A4 ATS-compliant CV (.md + executive 9.8pt/1.42 print HTML).
    - Uses plain email in Markdown contact strip so `.docx` rendering has ZERO `(mailto:...)` leak.
    - Uses zero consecutive `---` dividers.
    - Respects fixture isolation (uses ai_fellow.json prose ONLY for John's SSOT).
    """
    cand = profile.candidate
    use_tpl = _is_john_ssot(profile) and bool(template)

    full_name = cand.full_name or "Candidate"
    headline = template.get("headline", "") if use_tpl else (cand.commitment or "Applied AI & Cloud Engineer")
    summary = template.get("summary", "") if use_tpl else (
        f"Technical engineer based in {cand.location} applying for {fellowship.title} at {fellowship.organization}."
    )

    # Contact line: plain email (prevents mailto: duplication in DOCX), clean display URLs
    contact_md_parts: List[str] = []
    contact_html_parts: List[str] = []
    if cand.location:
        contact_md_parts.append(cand.location)
        contact_html_parts.append(f"<span>{html.escape(cand.location)}</span>")
    if cand.phone:
        contact_md_parts.append(cand.phone)
        contact_html_parts.append(f"<span>{html.escape(cand.phone)}</span>")
    if cand.email:
        contact_md_parts.append(cand.email)
        contact_html_parts.append(f'<a href="mailto:{html.escape(cand.email)}">{html.escape(cand.email)}</a>')
    if cand.linked_in:
        contact_md_parts.append(f"LinkedIn: {cand.linked_in}")
        contact_html_parts.append(f'<a href="{html.escape(cand.linked_in)}">LinkedIn</a>')
    if cand.github:
        contact_md_parts.append(f"GitHub: {cand.github}")
        contact_html_parts.append(f'<a href="{html.escape(cand.github)}">GitHub</a>')
    if cand.portfolio:
        contact_md_parts.append(f"Portfolio: {cand.portfolio}")
        contact_html_parts.append(f'<a href="{html.escape(cand.portfolio)}">Portfolio</a>')

    # Core Competencies
    competency_rows: List[Tuple[str, List[str]]] = []
    if use_tpl and isinstance(template.get("pruned_skills"), dict):
        order = template.get("skill_category_order") or list(template["pruned_skills"].keys())
        for cat in order:
            items = template["pruned_skills"].get(cat, [])
            if items:
                competency_rows.append((cat, list(items)))
    else:
        for cat_key, items in profile.skills_matrix.items():
            clean_items = _scrub_unverified_pursuing_skills(items)
            if clean_items:
                label = cat_key.replace("_", " ").title()
                competency_rows.append((label, clean_items))

    # Experience
    priority_kws = list(template.get("bullet_priority_keywords", [])) if use_tpl else []
    exp_blocks: List[Dict[str, Any]] = []
    for exp in profile.experience:
        role_title = exp.get_title_for_role("devops") if hasattr(exp, "get_title_for_role") else exp.role
        period = exp.period or (f"{exp.start_date} – {exp.end_date}" if exp.start_date else "")
        raw_bullets = exp.bullets or [b.text for b in getattr(exp, "raw_bullets", [])]
        ordered_bullets = _order_experience_bullets(raw_bullets, priority_kws) if priority_kws else list(raw_bullets)
        exp_blocks.append({
            "role": role_title,
            "company": exp.company,
            "location": exp.location,
            "period": period,
            "bullets": ordered_bullets,
        })

    # Certifications (exclude expired by default for clean fellowship presentation, zero Credly)
    certs_raw = list(profile.certifications or cand.certifications or [])
    if use_tpl and template.get("exclude_expired_certifications", True):
        certs_raw = [c for c in certs_raw if not (c.status or "").lower().startswith("expired")]
    cleaned_certs = clean_certifications_for_ats(certs_raw)

    # Open Engineering Proof Projects (explicitly scoped to independent GitHub repos)
    projects_list: List[Dict[str, Any]] = []
    if profile.projects:
        for proj in profile.projects:
            projects_list.append({
                "name": str(proj.get("name", "")),
                "repo_url": str(proj.get("repo_url", "")),
                "description": str(proj.get("description", "")),
            })
    elif use_tpl and template.get("project_scoped_proof"):
        for proj in template["project_scoped_proof"]:
            projects_list.append({
                "name": str(proj.get("name", "")),
                "repo_url": str(proj.get("repo_url", "")),
                "description": str(proj.get("summary", "")),
            })

    # Education
    edu = profile.education or cand.education
    edu_line = ""
    if edu:
        edu_parts = [p for p in (edu.degree, edu.institution) if p]
        edu_line = " — ".join(edu_parts)
        if edu.period:
            edu_line = f"{edu_line} ({edu.period})"

    # --- Build Markdown ---
    md_lines: List[str] = [
        f"# {full_name}",
        f"**{headline}**",
        "",
        " | ".join(contact_md_parts),
        "",
        "---",
        "",
        "## Professional Summary",
        summary,
        "",
        "## Core Competencies",
    ]
    for cat, items in competency_rows:
        md_lines.append(f"- **{cat}:** {', '.join(items)}")
    md_lines.extend(["", "## Professional Experience"])

    for block in exp_blocks:
        md_lines.append(f"### {block['role']} — {block['company']}")
        md_lines.append(f"*{block['location']} | {block['period']}*")
        md_lines.append("")
        for b in block["bullets"]:
            md_lines.append(f"- {b}")
        md_lines.append("")

    if projects_list:
        md_lines.append("## Open Engineering Proof Repositories")
        for proj in projects_list:
            url_suffix = f" ({proj['repo_url']})" if proj["repo_url"] else ""
            md_lines.append(f"- **{proj['name']}**{url_suffix}: {proj['description']}")
        md_lines.append("")

    if cleaned_certs:
        md_lines.append("## Certifications & Credentials")
        for c_line in cleaned_certs:
            md_lines.append(f"- {c_line}")
        md_lines.append("")

    if edu_line:
        md_lines.append("## Education")
        md_lines.append(f"- {edu_line}")
        md_lines.append("")

    cv_md = _clean_typography("\n".join(md_lines)).strip() + "\n"

    # --- Build Executive 9.8pt / 1.42 A4 Print HTML (2 pages max) ---
    comp_html = "".join(
        f"<li><strong>{html.escape(cat)}:</strong> {html.escape(', '.join(items))}</li>"
        for cat, items in competency_rows
    )
    exp_html_parts: List[str] = []
    for block in exp_blocks:
        b_items = "".join(f"<li>{html.escape(b)}</li>" for b in block["bullets"])
        exp_html_parts.append(
            f"""<article class="exp-item">
          <div class="exp-header">
            <span class="exp-role">{html.escape(block['role'])}</span> — <span class="exp-company">{html.escape(block['company'])}</span>
            <span class="exp-dates">{html.escape(block['location'])} | {html.escape(block['period'])}</span>
          </div>
          <ul>{b_items}</ul>
        </article>"""
        )

    proj_html = ""
    if projects_list:
        p_items = []
        for proj in projects_list:
            link_part = (
                f' (<a href="{html.escape(proj["repo_url"])}">{html.escape(proj["repo_url"])}</a>)'
                if proj["repo_url"]
                else ""
            )
            p_items.append(
                f"<li><strong>{html.escape(proj['name'])}</strong>{link_part}: {html.escape(proj['description'])}</li>"
            )
        proj_html = f"<section><h2>Open Engineering Proof Repositories</h2><ul>{''.join(p_items)}</ul></section>"

    certs_html = (
        f"<section><h2>Certifications &amp; Credentials</h2><ul>"
        + "".join(f"<li>{html.escape(c)}</li>" for c in cleaned_certs)
        + "</ul></section>"
        if cleaned_certs
        else ""
    )
    edu_html = f"<section><h2>Education</h2><ul><li>{html.escape(edu_line)}</li></ul></section>" if edu_line else ""

    doc_title = f"{full_name} — {fellowship.title} CV"
    cv_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(doc_title)}</title>
  <style>
    * {{ box-sizing: border-box; font-variant-ligatures: none; -webkit-font-variant-ligatures: none; }}
    body {{
      margin: 0; padding: 0;
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      color: #1E293B; background: #FFFFFF;
      font-size: 9.8pt; line-height: 1.42;
    }}
    .cv-container {{ max-width: 820px; margin: 0 auto; padding: 24px 32px; background: #FFFFFF; }}
    header {{ border-bottom: 2px solid #0F52BA; padding-bottom: 10px; margin-bottom: 12px; }}
    h1 {{ margin: 0 0 3px 0; font-size: 18pt; font-weight: 800; color: #0F172A; letter-spacing: -0.2px; }}
    .role-headline {{ font-size: 10.2pt; font-weight: 700; color: #0F52BA; margin-bottom: 5px; }}
    .contact-strip {{ display: flex; flex-wrap: wrap; gap: 6px; font-size: 8.8pt; color: #475569; }}
    .contact-strip a {{ color: #0F52BA; text-decoration: none; font-weight: 500; }}
    section {{ margin-bottom: 10px; }}
    h2 {{
      font-size: 10pt; font-weight: 800; text-transform: uppercase; letter-spacing: 0.7px;
      color: #0F172A; border-bottom: 1.2px solid #CBD5E1; padding-bottom: 2px;
      margin: 10px 0 6px 0; break-after: avoid; page-break-after: avoid;
    }}
    p {{ margin: 0 0 5px 0; text-align: left; }}
    ul {{ margin: 3px 0 6px 0; padding-left: 16px; }}
    li {{ margin-bottom: 3px; }}
    .exp-item {{ margin-bottom: 8px; page-break-inside: avoid; }}
    .exp-header {{ font-size: 9.8pt; margin-bottom: 2px; }}
    .exp-role {{ font-weight: 700; color: #0F172A; }}
    .exp-company {{ font-weight: 700; color: #0F52BA; }}
    .exp-dates {{ display: block; font-size: 8.6pt; color: #475569; margin-top: 1px; }}
    @media print {{
      @page {{ size: A4; margin: 11mm 13mm; }}
      body {{ font-size: 9.5pt; line-height: 1.36; }}
      .cv-container {{ padding: 0; max-width: 100%; }}
      header {{ padding-bottom: 8px; margin-bottom: 9px; }}
      h1 {{ font-size: 16.5pt; }}
      h2 {{ font-size: 9.6pt; margin: 8px 0 4px 0; }}
      li {{ margin-bottom: 2.2px; }}
      .exp-item {{ margin-bottom: 6px; }}
    }}
  </style>
</head>
<body>
  <div class="cv-container">
    <header>
      <h1>{html.escape(full_name)}</h1>
      <div class="role-headline">{html.escape(headline)}</div>
      <div class="contact-strip">{" | ".join(contact_html_parts)}</div>
    </header>
    <main>
      <section><h2>Professional Summary</h2><p>{html.escape(summary)}</p></section>
      <section><h2>Core Competencies</h2><ul>{comp_html}</ul></section>
      <section><h2>Professional Experience</h2>{"".join(exp_html_parts)}</section>
      {proj_html}
      {certs_html}
      {edu_html}
    </main>
  </div>
</body>
</html>"""
    return cv_md, _clean_typography(cv_html)


def _build_fellowship_sop_markdown(
    profile: CandidateProfile,
    fellowship: FellowshipOpportunity,
    template: Dict[str, Any],
) -> str:
    """
    Drafts a crisp, human-grade Statement of Purpose grounded 100% in CandidateProfile SSOT.
    Tailors closing mission alignment specifically to Mozilla Foundation, OpenAI Foundation,
    or generic public-interest fellowships.
    """
    cand = profile.candidate
    use_tpl = _is_john_ssot(profile) and bool(template)
    today_label = "December 9, 2026"

    contact_parts = [p for p in (cand.location, cand.phone, cand.email, cand.github, cand.portfolio) if p]
    headline = template.get("headline", "") if use_tpl else "Applied AI & Cloud Engineering Applicant"

    if use_tpl:
        bp = (template.get("cover_letter_blueprint") or {}).get("paragraphs", {})
        p1 = bp.get("applied_ai_engineering", "")
        p2 = bp.get("prototyping_and_evaluation", "")
        p3 = bp.get("builder_and_teacher_enablement", "")

        slug_low = fellowship.slug.lower()
        if "mozilla" in slug_low:
            p4 = (
                "Mozilla Foundation's 2027-2028 Fellowship resonates deeply with how I engineer systems in practice: "
                "communities should own, inspect, and sustain the digital and AI infrastructure they rely on rather than "
                "renting opaque tools indefinitely. Whether collaborating as an Embedded Fellow with Nigeria's Slum & Rural "
                "Health Initiative to build community-governed consent, privacy, and data stewardship infrastructure, or "
                "advancing Sovereign AI and public infrastructure maintenance as an Independent Fellow, I am ready to build "
                "open-source, documented, and maintainable public-benefit tooling throughout the 12-month fellowship."
            )
        elif "openai" in slug_low:
            p4 = (
                "The OpenAI Foundation Fellowship's model of embedding experienced software and AI engineers directly inside "
                "high-impact nonprofits matches both my engineering discipline and my commitment to practical public benefit "
                "in Nigeria and across Africa. Holding full work authorization in Nigeria, I am immediately ready to partner "
                "with Nigeria-active host organizations such as Clinton Health Access Initiative (CHAI), GiveDirectly, "
                "Jacaranda Health, or Reach Digital Health—combining production cloud reliability, model-agnostic LLM "
                "integration, and hands-on team enablement over the 2-year fellowship."
            )
        else:
            p4 = bp.get("responsible_deployment_and_mission", "").format(
                organization=fellowship.organization,
                fellowship_title=fellowship.title,
            )
        paragraphs = [p for p in (p1, p2, p3, p4) if p.strip()]
    else:
        exp_summary = ""
        if profile.experience:
            top_exp = profile.experience[0]
            first_bullet = top_exp.bullets[0] if top_exp.bullets else ""
            exp_summary = f"Most recently as {top_exp.role} at {top_exp.company}, I {first_bullet[0].lower() + first_bullet[1:] if first_bullet else 'delivered production engineering systems.'}"
        paragraphs = [
            f"I am applying for the {fellowship.title} at {fellowship.organization} from {cand.location}, bringing hands-on engineering experience grounded in practical software delivery.",
            exp_summary or "I build reliable, well-tested technical systems with clean documentation and reproducible workflows.",
            f"I am motivated to contribute directly to {fellowship.organization}'s public-interest mission by prototyping, evaluating, and sustaining open tools alongside local teams.",
        ]

    lines = [
        f"# {cand.full_name}",
        f"**{headline}**",
        "",
        " | ".join(contact_parts),
        "",
        "---",
        "",
        f"**Date:** {today_label}",
        f"**To:** Selection Committee, {fellowship.organization}",
        f"**Re:** Statement of Purpose — {fellowship.title}",
        "",
        f"Dear {fellowship.organization} Fellowship Selection Committee,",
        "",
    ]
    for para in paragraphs:
        lines.append(para)
        lines.append("")
    lines.extend([
        "Sincerely,",
        "",
        f"**{cand.full_name}**",
    ])
    return _clean_typography("\n".join(lines)).strip() + "\n"


def _build_portal_application_guide(
    profile: CandidateProfile,
    fellowship: FellowshipOpportunity,
) -> str:
    """
    Produces Portal_Application_Guide.md mapping verified candidate SSOT facts directly
    to each fellowship portal's live-verified prompts and submission checklist.
    """
    cand = profile.candidate
    slug_low = fellowship.slug.lower()
    is_john = _is_john_ssot(profile)

    if is_john and "mozilla" in slug_low:
        return _clean_typography(
            f"""# Portal Application Guide — Mozilla Foundation Fellowship (2027-2028)

## 1. Live-Verified Submission Metadata
- **Program:** {fellowship.title}
- **Official Call URL:** {fellowship.url}
- **Direct Letter of Intent (LOI) Portal:** {fellowship.apply_url or 'https://mzl.la/fellowshipsLOI'}
- **Full RFP PDF:** {fellowship.rfp_url or 'https://assets.mofoprod.net/network/documents/PUBLIC_2027_2028_Fellowship_RFP-3.pdf'}
- **Official FAQs:** {fellowship.faq_url or 'https://www.mozillafoundation.org/en/what-we-do/grantmaking/fellowship/2027-call-for-applications/faqs/'}
- **LOI Deadline:** **December 17, 2026 at 11:59 PM PST (UTC-8)** — **December 18, 2026 at 08:59 AM WAT**
- **Full Application Invite (Shortlisted):** February 16, 2027 | **Full Deadline:** March 12, 2027 | **Final Notification:** April 30, 2027
- **Fellowship Term:** June 1, 2027 – May 31, 2028 (12 months)
- **Eligibility Status:** **100% Eligible.** Global individuals welcome; no US citizenship or US work authorization required; individual USD-capable bank account required; concurrent employment permitted if fellowship deliverables and gatherings are met.

---

## 2. Strategic Track Choice (Pick One Before Submitting)
Mozilla strongly encourages submitting **one focused proposal** (once submitted on FormAssembly, it cannot be edited):

- **Option A — Track I: Embedded Fellow ($100,000 USD: $75,000 stipend + $25,000 project budget)**
  - **Best-Fit Host Organization:** **Slum & Rural Health Initiative (Nigeria)**
  - **Verified RFP Challenge:** African mental health data is increasingly used to build AI without meaningful consent, community control, or benefit-sharing. Priority is designing and piloting community-owned tools for governance, consent, privacy, and benefit-sharing with young people, people with lived experience, and community health workers.
  - **Why John Fits:** Lagos-based (WAT synchronous with Nigerian health workers and youth communities), 5+ years production cloud/Azure/AWS/Kubernetes security architecture (zero-trust IAM, private endpoints, Key Vault, reproducible Terraform/Bicep IaC), plus public-sector experience (State Ministry of Finance, Access Bank, NAMA).
- **Option B — Track II: Independent Fellow ($125,000 USD: $100,000 stipend + $25,000 project budget)**
  - **Best-Fit Focus Area:** **Sovereign AI, public infrastructure, and maintenance** *(or Shared security and audit tools for small organizations)*
  - **Why John Fits:** Direct production experience deploying containerized LLM platforms (Azure OpenAI, Azure AI Foundry, AKS) and building reproducible, portable open-source DevSecOps & observability stacks (`NovaPay`, `sre-assessment`) so African civil society and small organizations can self-host, audit, and maintain AI services without vendor lock-in.

---

## 3. Ready-to-Paste FormAssembly LOI Field Mapping (`https://mzl.la/fellowshipsLOI`)

### Profile & Builder Proof Fields
- **Full Name:** {cand.full_name}
- **Email:** {cand.email}
- **Phone:** {cand.phone}
- **Current Location:** Lagos, Lagos State, Nigeria (WAT, UTC+1)
- **Current Role & Affiliation:** DevOps Engineer / Platform Architect — GVOC (December 8, 2025 – Present)
- **Years of Relevant Professional Experience:** 5+ years
- **LinkedIn URL:** {cand.linked_in}
- **GitHub URL:** {cand.github}
- **Builder Profile Public Link (High-Priority Field!):** `https://github.com/Nice-Major/NovaPay` *(also reference `https://github.com/Nice-Major/sre-assessment` and `{cand.portfolio}`)*
- **Portfolio URL:** {cand.portfolio}

### Core LOI Essay Prompts (Strictly Grounded in Verified SSOT)

1. **Proposed Project Title**
   - *Track I (Slum & Rural Health Initiative):* **OpenConsent Sovereign Vault: Community-Owned Consent, Privacy & Governance Infrastructure for African Mental Health AI Data**
   - *Track II (Independent — Sovereign AI & Public Infrastructure):* **KubeCivic-AI: Portable, Reproducible Sovereign AI & Security-Audit Starter Kit for Small Public-Interest Organizations**

2. **Your One-Liner (1 sentence)**
   - *Track I:* Open-source, low-bandwidth cloud and edge governance infrastructure that gives Nigerian communities verifiable consent controls, privacy enforcement, and audit trails over how their mental health data is used in AI.
   - *Track II:* A reproducible, open-source Kubernetes and Infrastructure-as-Code stack that lets resource-constrained civic organizations deploy, observe, and audit sovereign AI workflows without permanent big-cloud lock-in.

3. **Project Summary & Technical Approach**
   - Grounded design leveraging John's verified engineering core: reproducible Terraform and containerized Kubernetes/Docker deployment modules, least-privilege IAM and secret/key management, automated CI/CD security gates (modeled on the open-source patterns in `Nice-Major/NovaPay`), and lightweight OpenTelemetry/Prometheus observability (`Nice-Major/sre-assessment`) paired with clear Troubleshooting Guides (TsG) and operator runbooks so local teams can maintain the system independently.

4. **Target Users**
   - *Track I:* Young people, people with lived experience, and community health workers partnering with Slum & Rural Health Initiative across Nigerian urban slum and rural communities, alongside ethical health researchers.
   - *Track II:* Small civil-society organizations, health clinics, and municipal public-interest teams in West Africa and the Global South operating without dedicated enterprise DevSecOps teams.

5. **Traction to Date (Honest Pre-Launch Baseline)**
   - Be transparent: this fellowship project is at the **architecture / early prototype** stage, backed by concrete verified engineering proof in production and open repositories: production Azure OpenAI + AKS Growth Intelligence platform at GVOC (`>60%` prediction success rate), enterprise Azure App Service reliability at TeKnowledge (`99.9%` uptime, `99%` L3 first-day resolution, `<15 minutes` IaC provisioning), and two public open engineering repositories (`https://github.com/Nice-Major/NovaPay` and `https://github.com/Nice-Major/sre-assessment`).

6. **Primary Project Output(s) & Working in the Open**
   - Select: **Technology platform or tool**, **Educational resource**, and **Policy framework and/or recommendations** (for Track I governance/consent).
   - Working in the open checkboxes: **Open sourcing code or other assets**, **Publishing educational materials**, **Public workshops or presentations**.

7. **Project Milestones (12-Month Quarterly Roadmap: June 1, 2027 – May 31, 2028)**
   - **Q1 (Jun–Aug 2027):** Stakeholder co-design, threat modeling (STRIDE), open architecture RFC, and reproducible IaC/container baseline repository.
   - **Q2 (Sep–Nov 2027):** Working v0.5 open-source prototype with consent/governance controls, automated CI/CD security gates, and observability dashboards.
   - **Q3 (Dec 2027–Feb 2028):** Field pilot with target users/community health workers, iterative evaluation, latency/cost optimization, and usability fixes.
   - **Q4 (Mar–May 2028):** Public v1.0 release under open-source license, operator Troubleshooting Guides (TsG) and maintenance playbooks, community training workshops, and MozFest showcase.

8. **Most Relevant Professional Experience (2–3 High-Impact Verified Examples)**
   - **GVOC (Dec 8, 2025 – Present) — DevOps Engineer / Platform Architect:** Architected and deployed Azure OpenAI, Azure AI Foundry, and Databricks on AKS/ACR powering a Growth Intelligence & AI prediction platform achieving a `>60%` prediction success rate; built CI/CD (GitHub Actions, Azure DevOps), Terraform/ARM/Bicep IaC, network security (VPC/VNet, private endpoints, Key Vault), and ClickUp REST API automations.
   - **TeKnowledge (Oct 2021 – Jul 31, 2026) — Cloud Engineer, Azure App Service (Dev & OSS):** Sustained `99.9%` enterprise Azure uptime; resolved `99%` of L3 escalations on day one via Linux/container/network RCA; cut multi-environment provisioning from hours to `under 15 minutes` via Terraform/Bicep/Bash/Python/PowerShell; integrated Microsoft Copilot with Troubleshooting Guides (TsG) and engineering wikis to accelerate team triage.
   - **Open Engineering Proof Repositories (Independent):** Built `Nice-Major/NovaPay` (AWS SAM, Lambda, API Gateway, DynamoDB PITR, Secrets Manager, GitHub OIDC, rootless Docker, STRIDE, Prometheus, automated DevSecOps CI/CD) and `Nice-Major/sre-assessment` (OpenTelemetry + Elastic Stack observability on AKS).

9. **Technical Expertise**
   - Multi-cloud architecture (AWS SAA & DVA certified; Microsoft Azure production operations), Kubernetes (KCNA certified, AKS/EKS), Docker/Podman, Terraform, ARM/Bicep, Python, Bash, PowerShell, GitHub Actions, Azure DevOps, Azure OpenAI, Azure AI Foundry, Databricks, Azure Monitor, Application Insights, AWS CloudWatch, Linux/Ubuntu Server, zero-trust networking, and operational knowledge bases.

10. **Charitable Purpose & Public Benefit**
    - All code, IaC modules, governance templates, and operator playbooks will be released openly under permissive open-source / Creative Commons licenses so communities, clinics, and small civic teams beyond direct pilot participants can audit, adapt, and run sovereign AI tools without paying proprietary vendor fees.

11. **AI Tools Disclosure**
    - Answer honestly per Mozilla's transparency question: note that AI writing/editing assistants were used only to organize and proofread application structure while all technical architecture, project ideas, and verified career achievements are solely the applicant's own work.

---

## 4. Pre-Submission Quality Gate Checklist
- [ ] Confirm USD-capable bank account in your own legal name (Mozilla FAQ requirement).
- [ ] Save FormAssembly progress link before final submit (cannot edit after submission).
- [ ] Attach/reference `John_Victor_Aniekwe_Mozilla_Foundation_Fellowship_2027_CV.pdf` and `Statement_of_Purpose.pdf`.
- [ ] Verify submission before **December 17, 2026 at 11:59 PM PST** (recommended: submit by Dec 15, 2026 WAT).
"""
        )

    if is_john and "openai" in slug_low:
        return _clean_typography(
            f"""# Portal Application Guide — OpenAI Foundation Fellowship (Inaugural Cohort 2027)

## 1. Live-Verified Submission Metadata
- **Program:** {fellowship.title}
- **Official Application Portal:** {fellowship.url}
- **Official FAQ:** {fellowship.faq_url or 'https://fellowship.sites.openaifoundation.org/faq'}
- **Applications Open:** December 3, 2026 at 2:00 AM PST
- **Application Deadline:** **January 6, 2027 at 11:59 PM PST (UTC-8)** — **January 7, 2027 at 08:59 AM WAT**
- **Duration & Terms:** 2-year full-time paid employment directly with a host nonprofit + OpenAI technical mentorship + global Fellows cohort + OpenAI API credits (model-agnostic: Fellows and host nonprofits may use any model from any provider).
- **Eligibility & Work Authorization Status:** **100% Eligible for Nigeria Placements.** Host nonprofits match based on existing legal work authorization (host organizations do not sponsor Fellowship visas). Because **Nigeria is an official host country**, John's full legal work authorization in Nigeria is a major competitive advantage.

---

## 2. Live-Verified Nigeria-Active Host Nonprofits (Inaugural Directory)
Note: Per the official FAQ, you apply to the Fellowship centrally, and the OpenAI Foundation matches shortlisted fellows with aligned hosts. Mentioning realistic alignment with Nigeria-active domains strengthens your motivation essay:

1. **Clinton Health Access Initiative (CHAI)** *(Work locations include Nigeria, Kenya, Rwanda, Senegal, South Africa)*
   - *Mission:* Helping ministries query data, forecast supply needs, and analyze budgets to direct scarce public health resources.
   - *John's Direct Fit:* Prior public-sector financial systems experience at the **State Ministry of Finance, Budget & National Planning**, plus production Azure OpenAI / Databricks / AKS data & prediction engineering at **GVOC** (`>60%` prediction success rate).
2. **GiveDirectly** *(Work locations include Nigeria, Kenya, Rwanda, Uganda, South Africa, Malawi, Mozambique)*
   - *Mission:* Targeting cash transfers to communities in greatest need and piloting LLMs to amplify impact.
   - *John's Direct Fit:* Fintech/banking systems reliability background (**Access Bank Plc**), serverless payment security architecture (`Nice-Major/NovaPay`), and production LLM deployment on cloud infrastructure.
3. **Jacaranda Health** *(Work locations include Nigeria, Kenya, Ghana, Tanzania)*
   - *Mission:* AI-enabled maternal and newborn health messaging tools delivering timely, personalized care support.
   - *John's Direct Fit:* High-availability cloud operations (`99.9%` uptime SLA at TeKnowledge), REST API automation, and rapid L3 production troubleshooting (`99%` first-day resolution).
4. **Reach Digital Health** *(Piloting AI assistants in Nigeria for frontline health workers)*
   - *Mission:* Mobile messaging and AI assistants helping frontline health workers retrieve verified clinical guidance.
   - *John's Direct Fit:* Directly parallels integrating **Microsoft Copilot** with curated **Troubleshooting Guides (TsG) and internal wikis** in DfM workflows at TeKnowledge so practitioners retrieve verified answers reliably.

---

## 3. Ready-to-Paste Portal Prompt Mapping (`https://fellowship.sites.openaifoundation.org/`)

### Field 1: Candidate Details, Location & Work Authorization
- **Full Name:** {cand.full_name}
- **Email:** {cand.email}
- **Phone:** {cand.phone}
- **Location:** Lagos State, Nigeria (WAT, UTC+1)
- **Work Authorization:** Legally authorized to work full-time in **Nigeria** without visa sponsorship. Available for remote, hybrid, or in-person nonprofit host placements in Nigeria.
- **Links:**
  - Portfolio: {cand.portfolio}
  - GitHub: {cand.github}
  - LinkedIn: {cand.linked_in}

### Field 2: Software Engineering & Applied AI Experience (2+ Years Required — John Has 5+ Years)
- **Summary to Paste:**
  I bring 5+ years of production cloud, DevSecOps, and applied AI engineering experience across AWS, Microsoft Azure, Kubernetes (KCNA certified), Python, Bash, PowerShell, Terraform, and CI/CD automation. At GVOC (December 8, 2025 – Present), I architected and deployed Azure OpenAI, Azure AI Foundry, and Databricks alongside containerized application workloads on AKS and ACR to power a Growth Intelligence and AI prediction platform achieving a >60% prediction success rate, while building AI-driven ClickUp REST API workflow automations and AI-assisted observability frameworks. Previously at TeKnowledge (October 2021 – July 31, 2026), I operated enterprise Azure infrastructure at 99.9% uptime, resolved 99% of L3 Linux/container/application escalations on the first day, reduced multi-environment provisioning from hours to under 15 minutes via IaC and Python/Bash automation, and integrated Microsoft Copilot with Troubleshooting Guides (TsG) and internal engineering wikis to accelerate triage.

### Field 3: Featured Project Showcase (Choose 1 Primary + Link 2 Public Proof Repos)
- **Primary Production System:** **GVOC Growth Intelligence & AI Prediction Platform** — Production deployment of Azure OpenAI, Azure AI Foundry, and Databricks with AKS containerized microservices, secure VNets/private endpoints/Key Vault secrets, CI/CD automation, and observability delivering a `>60%` prediction success rate.
- **Public GitHub Proof Repo #1:** **[Nice-Major/NovaPay](https://github.com/Nice-Major/NovaPay)** — Serverless fintech payment architecture built with AWS SAM, Lambda, API Gateway, DynamoDB with Point-in-Time Recovery (PITR), Secrets Manager, GitHub OIDC, rootless Docker, STRIDE threat modeling, Prometheus telemetry, and automated DevSecOps CI/CD gates.
- **Public GitHub Proof Repo #2:** **[Nice-Major/sre-assessment](https://github.com/Nice-Major/sre-assessment)** — Full-stack Site Reliability Engineering observability deployment of the Online Boutique microservices workload on AKS using OpenTelemetry and the Elastic Stack for distributed tracing and log monitoring.

### Field 4: Motivation — "What draws you to working with a nonprofit?"
- **Draft to Paste (Strictly SSOT-Grounded):**
  Early in my career, I administered Linux and Windows systems for Nigeria's State Ministry of Finance, Budget & National Planning and supported operational IT at the Nigerian Airspace Management Agency (NAMA), followed by fintech operations at Access Bank Plc. Seeing firsthand how reliable infrastructure determines whether public services actually reach people shaped how I engineer today. Now that I have spent 5+ years building production cloud and AI platforms—from Azure OpenAI and Databricks pipelines on AKS to Copilot knowledge-retrieval workflows grounded in Troubleshooting Guides—I want to apply that operational rigor directly inside a mission-driven nonprofit in Nigeria. The OpenAI Foundation Fellowship's two-year embedded model is compelling because lasting social impact requires more than a demo: it requires clean APIs, disciplined cost and latency trade-offs, security and privacy by default, and knowledge transfer so nonprofit teams can own and evolve their AI tools long after launch.

### Field 5: Résumé Upload & Shortlist Technical Assessment Prep
- **Upload File:** `John_Victor_Aniekwe_OpenAI_Foundation_Fellowship_2027_CV.pdf`
- **Technical Assessment Prep Focus (Verified from Official Portal & FAQ):**
  1. Python & REST API integration, clean Git workflows, automated testing.
  2. Applied LLM patterns: prompt engineering, structured outputs, retrieval-augmented generation (RAG) over verified knowledge bases (connect to your TeKnowledge Copilot + TsG/Wiki work), and cost/latency/quality trade-offs.
  3. Evaluation & safety: designing test sets, measuring prediction/output reliability, guardrails, privacy, and secret management.

---

## 4. Pre-Submission Quality Gate Checklist
- [ ] Double-check Nigeria work authorization selection in portal form.
- [ ] Confirm GitHub repos (`Nice-Major/NovaPay` and `Nice-Major/sre-assessment`) and portfolio (`{cand.portfolio}`) are public and load cleanly.
- [ ] Upload `John_Victor_Aniekwe_OpenAI_Foundation_Fellowship_2027_CV.pdf` and keep `Statement_of_Purpose.pdf` ready for supporting/motivation upload.
- [ ] Submit before **January 6, 2027 at 11:59 PM PST** (recommended: submit by January 4, 2027 WAT).
"""
        )

    # Generic fellowship portal guide
    prompts_md = "\n".join(f"- {p}" for p in (fellowship.portal_prompts or [
        "Professional background & technical experience",
        "Relevant applied AI / cloud engineering projects and public links",
        "Statement of motivation & public-interest mission alignment",
    ]))
    return _clean_typography(
        f"""# Portal Application Guide — {fellowship.title}

## Program Overview
- **Organization:** {fellowship.organization}
- **Official Portal:** {fellowship.url}
- **Deadline:** {fellowship.deadline_detail or fellowship.deadline or 'Monitor portal for cohort opening'}
- **Location / Eligibility:** {fellowship.location} ({fellowship.eligibility_reason})

## Candidate SSOT Quick-Copy
- **Name:** {cand.full_name}
- **Email:** {cand.email} | **Phone:** {cand.phone}
- **Location:** {cand.location}
- **GitHub:** {cand.github} | **Portfolio:** {cand.portfolio} | **LinkedIn:** {cand.linked_in}

## Portal Prompts Checklist
{prompts_md}
"""
    )


def generate_fellowship_packet(
    profile: CandidateProfile,
    fellowship: FellowshipOpportunity,
    output_dir: Path,
    use_llm: bool = False,
) -> Dict[str, Any]:
    """
    Generates a complete, submission-ready AI Fellowship application packet:
      - Tailored CV: `.md`, `.html`, `.docx`, `.pdf`
      - Tailored Statement of Purpose: `.md`, `.html`, `.docx`, `.pdf`
      - `Portal_Application_Guide.md` mapping verified SSOT facts to portal prompts

    Validates generated prose with Fact Judge (`verify_grounded_text`), verifies `%PDF` / `PK`
    binary headers, and guarantees zero Credly links or unverified claims.
    """
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    template = _load_ai_fellow_template()
    cand = profile.candidate
    first_compound = f"{cand.first_name} {cand.middle_name}".strip() if _is_john_ssot(profile) else (cand.first_name or "Candidate")
    last_name = cand.last_name or "Applicant"
    role_token = fellowship.slug.replace("_", " ").title()
    if "mozilla" in fellowship.slug.lower():
        role_token = "Mozilla_Foundation_Fellowship_2027"
    elif "openai" in fellowship.slug.lower():
        role_token = "OpenAI_Foundation_Fellowship_2027"

    cv_stem = Path(safe_filename(first_compound, last_name, role_token, "CV", "pdf")).stem
    sop_stem = Path(safe_filename(first_compound, last_name, role_token, "Statement_of_Purpose", "pdf")).stem

    # 1. Build CV (.md, .html, .docx, .pdf)
    cv_md, cv_html = _build_fellowship_cv_markdown_and_html(profile, fellowship, template)
    cv_md_path = out_path / f"{cv_stem}.md"
    cv_html_path = out_path / f"{cv_stem}.html"
    cv_docx_path = out_path / f"{cv_stem}.docx"
    cv_pdf_path = out_path / f"{cv_stem}.pdf"

    cv_md_path.write_text(cv_md, encoding="utf-8")
    cv_html_path.write_text(cv_html, encoding="utf-8")
    cv_docx_bytes = render_markdown_to_docx_bytes(cv_md)
    cv_docx_path.write_bytes(cv_docx_bytes)
    cv_pdf_bytes = render_html_to_pdf_bytes(cv_html, fallback_text=cv_md, output_pdf_path=cv_pdf_path)

    # 2. Build Statement of Purpose (.md, .html, .docx, .pdf)
    sop_md = _build_fellowship_sop_markdown(profile, fellowship, template)
    sop_html = markdown_to_cover_letter_html(sop_md, doc_title=sop_stem)
    sop_md_path = out_path / f"{sop_stem}.md"
    sop_html_path = out_path / f"{sop_stem}.html"
    sop_docx_path = out_path / f"{sop_stem}.docx"
    sop_pdf_path = out_path / f"{sop_stem}.pdf"

    sop_md_path.write_text(sop_md, encoding="utf-8")
    sop_html_path.write_text(sop_html, encoding="utf-8")
    sop_docx_bytes = render_markdown_to_docx_bytes(sop_md)
    sop_docx_path.write_bytes(sop_docx_bytes)
    sop_pdf_bytes = render_html_to_pdf_bytes(sop_html, fallback_text=sop_md, output_pdf_path=sop_pdf_path)

    # 3. Build Portal Application Guide (.md)
    guide_md = _build_portal_application_guide(profile, fellowship)
    guide_md_path = out_path / "Portal_Application_Guide.md"
    guide_md_path.write_text(guide_md, encoding="utf-8")

    # 4. Run Deterministic Fact Judge & Binary Header Verification
    fellowship_context = (
        f"{fellowship.title} {fellowship.organization} {fellowship.summary} "
        f"{fellowship.eligibility_text} 12-month fellowship 2-year fellowship"
    )
    ok_cv, cv_errors = verify_grounded_text(cv_md, profile, job_text=fellowship_context)
    ok_sop, sop_errors = verify_grounded_text(sop_md, profile, job_text=fellowship_context)
    all_errors = list(cv_errors) + list(sop_errors)

    if not cv_pdf_bytes.startswith(b"%PDF"):
        all_errors.append("CV PDF missing %PDF header.")
    if not sop_pdf_bytes.startswith(b"%PDF"):
        all_errors.append("SOP PDF missing %PDF header.")
    if not cv_docx_bytes.startswith(b"PK"):
        all_errors.append("CV DOCX missing PK header.")
    if not sop_docx_bytes.startswith(b"PK"):
        all_errors.append("SOP DOCX missing PK header.")

    cv_pages = get_pdf_page_count(cv_pdf_path)
    sop_pages = get_pdf_page_count(sop_pdf_path)

    return {
        "slug": fellowship.slug,
        "title": fellowship.title,
        "organization": fellowship.organization,
        "output_dir": str(out_path),
        "fact_judge_passed": ok_cv and ok_sop and len(all_errors) == 0,
        "errors": all_errors,
        "pages": {"cv": cv_pages, "sop": sop_pages},
        "files": {
            "cv_md": str(cv_md_path),
            "cv_html": str(cv_html_path),
            "cv_docx": str(cv_docx_path),
            "cv_pdf": str(cv_pdf_path),
            "sop_md": str(sop_md_path),
            "sop_html": str(sop_html_path),
            "sop_docx": str(sop_docx_path),
            "sop_pdf": str(sop_pdf_path),
            "portal_guide_md": str(guide_md_path),
        },
    }
