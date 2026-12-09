"""
Pluggable 6-ATS Live Fetch & Parallel Rotation Engine.
Module: discovery.ats_providers

Queries official public unauthenticated endpoints across 6 live-verified ATS
platforms (Greenhouse, Lever US+EU, Ashby, SmartRecruiters, Workable, Personio)
using fair sequential or seeded-random board rotation, per-provider concurrency
and politeness budgets, Lever US->EU 404 fallback, SmartRecruiters 2-step detail
hydration, Workable 429 circuit-breaking, and post-eligibility priority feedback.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
import json
import logging
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from discovery.board_registry import (
    BoardRegistry,
    DEFAULT_REGISTRY_PATH,
    SUPPORTED_ATS_PROVIDERS,
)
from discovery.catalog_sync import sync_provider_catalog
from discovery.filters import evaluate_opportunity_eligibility
from discovery.models import JobOpportunity

logger = logging.getLogger(__name__)

ATS_USER_AGENT = "CareerAutomation/1.0 (+https://nice-major.github.io/Nice-Major/; ATSBoardDiscovery)"
ATS_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
SMARTRECRUITERS_MAX_PAGES = 3
SMARTRECRUITERS_PAGE_SIZE = 100
SMARTRECRUITERS_MAX_DETAIL_FETCHES = 15

LEVER_COUNTRY_NAMES = {
    "fr": "France",
    "ng": "Nigeria",
    "gb": "United Kingdom",
    "uk": "United Kingdom",
    "us": "United States",
    "ca": "Canada",
    "de": "Germany",
    "nl": "Netherlands",
    "es": "Spain",
    "ie": "Ireland",
    "au": "Australia",
    "in": "India",
    "br": "Brazil",
}

_ROLE_STOPWORDS = frozenset({
    "a", "an", "and", "at", "for", "in", "of", "on", "or", "the", "to", "with",
    "senior", "sr", "junior", "jr", "mid", "lead", "staff", "principal", "head",
    "l1", "l2", "l3", "i", "ii", "iii", "iv",
})


@dataclass(frozen=True)
class ATSProviderProfile:
    provider: str
    display_name: str
    env_var: str
    max_workers: int
    min_delay_sec: float
    wall_clock_cap_sec: float
    request_timeout_sec: int = 8


ATS_PROVIDER_PROFILES: Dict[str, ATSProviderProfile] = {
    "greenhouse": ATSProviderProfile(
        provider="greenhouse",
        display_name="Greenhouse Public Job Boards",
        env_var="GREENHOUSE_BOARD_TOKENS",
        max_workers=4,
        min_delay_sec=0.15,
        wall_clock_cap_sec=60.0,
    ),
    "lever": ATSProviderProfile(
        provider="lever",
        display_name="Lever Public Job Boards",
        env_var="LEVER_SITE_NAMES",
        max_workers=1,
        min_delay_sec=1.0,
        wall_clock_cap_sec=90.0,
    ),
    "ashby": ATSProviderProfile(
        provider="ashby",
        display_name="Ashby Public Job Boards",
        env_var="ASHBY_BOARD_NAMES",
        max_workers=4,
        min_delay_sec=0.15,
        wall_clock_cap_sec=60.0,
    ),
    "smartrecruiters": ATSProviderProfile(
        provider="smartrecruiters",
        display_name="SmartRecruiters Public Job Boards",
        env_var="SMARTRECRUITERS_COMPANY_IDS",
        max_workers=4,
        min_delay_sec=0.15,
        wall_clock_cap_sec=60.0,
    ),
    "workable": ATSProviderProfile(
        provider="workable",
        display_name="Workable Public Job Boards",
        env_var="WORKABLE_ACCOUNT_SLUGS",
        max_workers=2,
        min_delay_sec=0.5,
        wall_clock_cap_sec=60.0,
    ),
    "personio": ATSProviderProfile(
        provider="personio",
        display_name="Personio Public Job Boards",
        env_var="PERSONIO_SUBDOMAINS",
        max_workers=4,
        min_delay_sec=0.15,
        wall_clock_cap_sec=60.0,
    ),
}


def default_ats_fetch(
    url: str,
    timeout: int = 8,
    max_bytes: int = ATS_MAX_RESPONSE_BYTES,
) -> Tuple[int, bytes]:
    """Fetches an ATS board endpoint via stdlib urllib."""
    req = Request(
        url,
        headers={
            "User-Agent": ATS_USER_AGENT,
            "Accept": "application/json, application/xml, text/xml, */*",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), resp.read(max_bytes)
    except HTTPError as exc:
        return exc.code, b""
    except (URLError, OSError, Exception) as exc:
        logger.debug("ATS fetch failed for %s: %s", url, exc)
        return 0, b""


def _clean_html(value: Any) -> str:
    if not value:
        return ""
    decoded = unescape(str(value))
    stripped = re.sub(r"<[^>]+>", " ", decoded)
    return re.sub(r"\s+", " ", stripped).strip()


def _format_date(value: Any) -> str:
    """Normalizes ISO date strings or millisecond Unix epoch timestamps to YYYY-MM-DD."""
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        try:
            num = float(value)
            if num > 1e11:  # milliseconds epoch (Lever)
                num = num / 1000.0
            if num > 0:
                return datetime.fromtimestamp(num, tz=timezone.utc).strftime("%Y-%m-%d")
        except (ValueError, OSError, OverflowError):
            return ""
    text = str(value).strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    return text[:10]


def _word_match(token: str, haystack: str) -> bool:
    if len(token) <= 3:
        return re.search(rf"\b{re.escape(token)}\b", haystack) is not None
    return token in haystack


_NON_TECH_TITLE_BLOCKLIST_RE = re.compile(
    r"\b(?:sales|account executive|business development|bdr|sdr|marketing|marketer|"
    r"recruiter|recruiting|talent acquisition|human resources|hr|people ops|people operations|"
    r"copywriter|content writer|office manager|executive assistant|legal|counsel|attorney|"
    r"accountant|accounting|payroll|finance|customer success|social media|brand manager|"
    r"public relations)\b",
    flags=re.IGNORECASE,
)

_AMBIGUOUS_BARE_TERMS = frozenset({"support", "system", "systems", "platform", "administrator", "specialist"})

_TECH_QUALIFIER_TERMS = (
    "cloud", "technical", "l3", "it", "devops", "devsecops", "linux", "windows",
    "ai", "ml", "mlops", "data", "infrastructure", "kubernetes", "k8s", "production",
    "sre", "site reliability", "security", "network", "server", "aws", "azure",
    "application", "service desk", "help desk", "desktop", "systems",
)


def _has_tech_qualifier(title_lower: str) -> bool:
    return any(_word_match(q, title_lower) for q in _TECH_QUALIFIER_TERMS)


def filter_role_matches(
    opportunities: List[JobOpportunity],
    query_roles: Optional[Sequence[str]],
) -> List[JobOpportunity]:
    """
    Filters postings against configured role titles.
    Supports both canonical Cloud/DevOps/Infra/Support role keyword groups AND
    arbitrary custom user role titles (e.g., 'AI Fellow', 'Security Engineer').
    Tightly requires tech qualifiers for bare single words ('support', 'system',
    'platform', 'administrator', 'specialist') and rejects non-tech noise titles.
    """
    if not query_roles:
        return opportunities

    strong_canonical_terms = set()
    ambiguous_canonical_terms = set()
    custom_role_clauses: List[Tuple[str, List[str]]] = []

    for raw_role in query_roles:
        role = str(raw_role or "").strip()
        if not role:
            continue
        normalized = role.casefold()
        matched_canonical = False

        if any(k in normalized for k in ("devops", "dev(sec)ops", "devsecops", "site reliability", "sre", "platform engineer")):
            strong_canonical_terms.update(("devops", "devsecops", "site reliability", "sre", "platform engineer", "kubernetes", "mlops", "production engineer"))
            ambiguous_canonical_terms.add("platform")
            matched_canonical = True
        if "cloud" in normalized:
            strong_canonical_terms.add("cloud")
            matched_canonical = True
        if any(k in normalized for k in ("system", "infrastructure", "linux")):
            strong_canonical_terms.update(("infrastructure", "linux", "sysadmin"))
            ambiguous_canonical_terms.update(("system", "administrator"))
            matched_canonical = True
        if any(k in normalized for k in ("support", "specialist", "it administrator")):
            strong_canonical_terms.update(("it administrator", "it specialist", "technical support", "cloud support", "application support", "service desk"))
            ambiguous_canonical_terms.update(("support", "specialist"))
            matched_canonical = True

        if not matched_canonical:
            tokens = [t for t in re.findall(r"[a-z0-9]+", normalized) if t not in _ROLE_STOPWORDS]
            if not tokens:
                tokens = re.findall(r"[a-z0-9]+", normalized)
            if tokens:
                custom_role_clauses.append((normalized, tokens))

    if not strong_canonical_terms and not ambiguous_canonical_terms and not custom_role_clauses:
        return opportunities

    matched: List[JobOpportunity] = []
    for opp in opportunities:
        title_lower = str(opp.title or "").casefold()
        haystack = f"{title_lower} {' '.join(opp.tags)}".casefold()

        # Check custom clauses first (explicit user-requested custom roles)
        custom_hit = any(
            full_phrase in haystack or all(_word_match(tok, haystack) for tok in tokens)
            for full_phrase, tokens in custom_role_clauses
        )
        if custom_hit:
            matched.append(opp)
            continue

        # Reject non-tech business/HR/Sales/Marketing noise titles for canonical tech searches
        if _NON_TECH_TITLE_BLOCKLIST_RE.search(title_lower):
            continue

        hit = any(_word_match(term, haystack) for term in strong_canonical_terms)
        if not hit and ambiguous_canonical_terms:
            # Bare single words ('support', 'system', 'platform', 'administrator', 'specialist')
            # must be paired with an explicit technical qualifier in the title.
            if _has_tech_qualifier(title_lower):
                hit = any(_word_match(term, title_lower) for term in ambiguous_canonical_terms)

        if hit:
            matched.append(opp)
    return matched


def build_board_url(provider: str, slug: str, offset: int = 0) -> str:
    """Returns the official public unauthenticated API endpoint for a provider+slug."""
    prov = provider.strip().casefold()
    if prov == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    if prov == "lever":
        is_eu = slug.casefold().startswith("eu:")
        site = slug[3:] if is_eu else slug
        host = "api.eu.lever.co" if is_eu else "api.lever.co"
        return f"https://{host}/v0/postings/{site}?mode=json"
    if prov == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    if prov == "smartrecruiters":
        return (
            f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
            f"?limit={SMARTRECRUITERS_PAGE_SIZE}&offset={offset}"
        )
    if prov == "workable":
        return f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
    if prov == "personio":
        return f"https://{slug}.jobs.personio.com/xml"
    raise ValueError(f"Unsupported ATS provider: {provider}")


def parse_greenhouse_postings(slug: str, company: str, body: bytes) -> List[JobOpportunity]:
    payload = json.loads(body.decode("utf-8"))
    postings = payload.get("jobs", []) if isinstance(payload, dict) else []
    results: List[JobOpportunity] = []
    for item in postings:
        if not isinstance(item, dict):
            continue
        loc = item.get("location", "")
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        title = str(item.get("title", "") or "").strip()
        url = str(item.get("absolute_url", "") or "").strip()
        if not title or not url:
            continue
        results.append(JobOpportunity(
            id=str(item.get("id", "")),
            title=title,
            company=str(item.get("companyName") or company or slug),
            location=str(loc or ""),
            description=_clean_html(item.get("content") or item.get("description") or ""),
            url=url,
            source="greenhouse",
            posted_date=_format_date(item.get("updated_at") or item.get("updatedAt") or item.get("created_at")),
            is_remote=bool(re.search(r"\bremote\b", str(loc or ""), re.IGNORECASE)),
            raw_data=item,
        ))
    return results


def parse_lever_postings(slug: str, company: str, body: bytes) -> List[JobOpportunity]:
    payload = json.loads(body.decode("utf-8"))
    postings = payload if isinstance(payload, list) else []
    results: List[JobOpportunity] = []
    for item in postings:
        if not isinstance(item, dict):
            continue
        categories = item.get("categories")
        if not isinstance(categories, dict):
            categories = {}
        title = str(item.get("text") or item.get("title") or "").strip()
        url = str(item.get("hostedUrl") or item.get("applyUrl") or "").strip()
        if not title or not url:
            continue
        loc = categories.get("location", item.get("location", ""))
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        is_remote = str(item.get("workplaceType", "")).casefold() == "remote"
        country = item.get("country")
        if isinstance(country, dict):
            country = country.get("name") or country.get("code")
        country_str = str(country or "").strip()
        if country_str and is_remote:
            country_name = LEVER_COUNTRY_NAMES.get(country_str.casefold(), country_str)
            loc_text = str(loc or "").strip()
            if not re.search(r"\b(?:worldwide|anywhere|global)\b", loc_text, re.IGNORECASE):
                loc = f"Remote - {country_name}"
        desc = (
            item.get("descriptionPlain")
            or _clean_html(item.get("description"))
            or item.get("openingPlain")
            or ""
        )
        results.append(JobOpportunity(
            id=str(item.get("id", "")),
            title=title,
            company=str(item.get("companyName") or company or slug),
            location=str(loc or ""),
            description=str(desc or ""),
            url=url,
            source="lever",
            posted_date=_format_date(item.get("createdAt") or item.get("updatedAt")),
            is_remote=is_remote,
            raw_data=item,
        ))
    return results


def parse_ashby_postings(slug: str, company: str, body: bytes) -> List[JobOpportunity]:
    payload = json.loads(body.decode("utf-8"))
    postings = payload.get("jobs", []) if isinstance(payload, dict) else []
    results: List[JobOpportunity] = []
    for item in postings:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "") or "").strip()
        url = str(item.get("jobUrl") or item.get("applyUrl") or item.get("hostedUrl") or "").strip()
        if not title or not url:
            continue
        loc = item.get("location", "")
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        is_remote = bool(item.get("isRemote", False)) or str(item.get("workplaceType", "")).casefold() == "remote"
        desc = item.get("descriptionPlain") or _clean_html(item.get("descriptionHtml") or item.get("description") or "")
        results.append(JobOpportunity(
            id=str(item.get("id", "")),
            title=title,
            company=str(item.get("companyName") or company or slug),
            location=str(loc or ""),
            description=str(desc or ""),
            url=url,
            source="ashby",
            posted_date=_format_date(item.get("publishedAt") or item.get("updatedAt") or item.get("createdAt")),
            is_remote=is_remote,
            raw_data=item,
        ))
    return results


def parse_smartrecruiters_list(slug: str, company: str, body: bytes) -> Tuple[List[JobOpportunity], int]:
    """Parses one page of SmartRecruiters postings list, returning (opportunities, total_found)."""
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict):
        return [], 0
    total_found = int(payload.get("totalFound", 0) or 0)
    content = payload.get("content", [])
    if not isinstance(content, list):
        return [], total_found

    results: List[JobOpportunity] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        title = str(item.get("name") or "").strip()
        posting_id = str(item.get("id") or "").strip()
        if not title or not posting_id:
            continue
        comp_obj = item.get("company")
        comp_name = comp_obj.get("name", "") if isinstance(comp_obj, dict) else ""
        loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
        is_remote = bool(loc_obj.get("remote", False))
        full_loc = str(loc_obj.get("fullLocation") or "").strip()
        country = str(loc_obj.get("country") or "").strip()
        city = str(loc_obj.get("city") or "").strip()
        country_name = LEVER_COUNTRY_NAMES.get(country.casefold(), country.upper() if len(country) == 2 else country)
        if not full_loc:
            full_loc = ", ".join(part for part in (city, country_name) if part)
        if is_remote:
            if full_loc and not re.search(r"\b(?:remote|worldwide|anywhere|global)\b", full_loc, re.IGNORECASE):
                full_loc = f"Remote - {country_name or full_loc}"
            elif not full_loc:
                full_loc = "Remote"

        ref_url = str(item.get("ref") or "").strip()
        public_url = f"https://jobs.smartrecruiters.com/{slug}/{posting_id}"
        results.append(JobOpportunity(
            id=posting_id,
            title=title,
            company=str(comp_name or company or slug),
            location=full_loc,
            description="",
            url=public_url,
            source="smartrecruiters",
            posted_date=_format_date(item.get("releasedDate")),
            is_remote=is_remote,
            raw_data={"ref": ref_url, "slug": slug, "location": loc_obj},
        ))
    return results, total_found


def hydrate_smartrecruiters_detail(
    opp: JobOpportunity,
    fetcher: Callable[[str, int, int], Tuple[int, bytes]],
    timeout: int = 8,
) -> None:
    """Fetches full description and canonical postingUrl for a title-matched SmartRecruiters job."""
    ref = str(opp.raw_data.get("ref") or "").strip()
    if not ref:
        return
    status, body = fetcher(ref, timeout, 512 * 1024)
    if status != 200 or not body:
        return
    try:
        detail = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return
    if not isinstance(detail, dict):
        return

    posting_url = str(detail.get("postingUrl") or detail.get("applyUrl") or "").strip()
    if posting_url:
        opp.url = posting_url
    job_ad = detail.get("jobAd") if isinstance(detail.get("jobAd"), dict) else {}
    sections = job_ad.get("sections") if isinstance(job_ad.get("sections"), dict) else {}
    parts: List[str] = []
    for sec_key in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"):
        sec = sections.get(sec_key)
        if isinstance(sec, dict) and sec.get("text"):
            cleaned = _clean_html(sec["text"])
            if cleaned:
                parts.append(cleaned)
    if parts:
        opp.description = "\n\n".join(parts)


def parse_workable_postings(slug: str, company: str, body: bytes) -> List[JobOpportunity]:
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict):
        return []
    board_name = str(payload.get("name") or company or slug).strip()
    jobs = payload.get("jobs", [])
    if not isinstance(jobs, list):
        return []
    results: List[JobOpportunity] = []
    for item in jobs:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or item.get("shortlink") or item.get("application_url") or "").strip()
        if not title or not url:
            continue
        is_remote = bool(item.get("telecommuting", False))
        city = str(item.get("city") or "").strip()
        country = str(item.get("country") or "").strip()
        loc_parts = [p for p in (city, country) if p]
        location = ", ".join(loc_parts)
        if is_remote:
            if country and not re.search(r"\b(?:worldwide|anywhere|global)\b", country, re.IGNORECASE):
                location = f"Remote - {country}"
            elif not location:
                location = "Remote"
            elif not re.search(r"\bremote\b", location, re.IGNORECASE):
                location = f"Remote - {location}"
        results.append(JobOpportunity(
            id=str(item.get("shortcode") or item.get("code") or ""),
            title=title,
            company=board_name,
            location=location,
            description=_clean_html(item.get("description") or ""),
            url=url,
            source="workable",
            posted_date=_format_date(item.get("published_on") or item.get("created_at")),
            is_remote=is_remote,
            raw_data=item,
        ))
    return results


def parse_personio_postings(slug: str, company: str, body: bytes) -> List[JobOpportunity]:
    root = ET.fromstring(body)
    results: List[JobOpportunity] = []
    for pos in root.findall(".//position"):
        pos_id = (pos.findtext("id") or "").strip()
        title = (pos.findtext("name") or "").strip()
        if not pos_id or not title:
            continue
        subcompany = (pos.findtext("subcompany") or "").strip()
        office = (pos.findtext("office") or "").strip()
        department = (pos.findtext("department") or "").strip()
        schedule = (pos.findtext("schedule") or "").strip()
        employment = (pos.findtext("employmentType") or "").strip()
        created_at = (pos.findtext("createdAt") or "").strip()

        desc_parts: List[str] = []
        for jd in pos.findall(".//jobDescription"):
            jd_name = (jd.findtext("name") or "").strip()
            jd_val = _clean_html(jd.findtext("value") or "")
            if jd_val:
                desc_parts.append(f"{jd_name}: {jd_val}" if jd_name else jd_val)
        description = "\n\n".join(desc_parts)

        homeoffice_signals = f"{office} {schedule} {title}"
        is_remote = bool(re.search(r"\b(?:remote|home[\s-]?office|worldwide|anywhere)\b", homeoffice_signals, re.IGNORECASE))
        location = office or ("Remote" if is_remote else "")
        if is_remote and location and not re.search(r"\bremote\b", location, re.IGNORECASE):
            location = f"Remote - {location}"

        results.append(JobOpportunity(
            id=pos_id,
            title=title,
            company=subcompany or company or slug,
            location=location,
            description=description,
            url=f"https://{slug}.jobs.personio.com/job/{pos_id}",
            source="personio",
            posted_date=_format_date(created_at),
            is_remote=is_remote,
            contract_type=employment or "full-time",
            tags=[t for t in (department, schedule) if t],
        ))
    return results


def parse_provider_postings(
    provider: str,
    slug: str,
    company: str,
    body: bytes,
    detail_fetcher: Optional[Callable[[str, int, int], Tuple[int, bytes]]] = None,
    query_roles: Optional[Sequence[str]] = None,
    max_detail_fetches: int = SMARTRECRUITERS_MAX_DETAIL_FETCHES,
) -> List[JobOpportunity]:
    """Unified parser entry point for all 6 ATS providers."""
    prov = provider.strip().casefold()
    if prov == "greenhouse":
        return parse_greenhouse_postings(slug, company, body)
    if prov == "lever":
        return parse_lever_postings(slug, company, body)
    if prov == "ashby":
        return parse_ashby_postings(slug, company, body)
    if prov == "workable":
        return parse_workable_postings(slug, company, body)
    if prov == "personio":
        return parse_personio_postings(slug, company, body)
    if prov == "smartrecruiters":
        opps, _ = parse_smartrecruiters_list(slug, company, body)
        matched = filter_role_matches(opps, query_roles) if query_roles else opps
        if detail_fetcher:
            for opp in matched[:max_detail_fetches]:
                hydrate_smartrecruiters_detail(opp, detail_fetcher)
        return matched
    raise ValueError(f"Unsupported ATS provider: {provider}")


class _RatePacer:
    """Thread-safe minimum-interval pacer for a single ATS host."""

    def __init__(self, min_delay_sec: float) -> None:
        self._min_delay = max(0.0, float(min_delay_sec))
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self, deadline: float) -> bool:
        """Waits until next request slot; returns False if deadline already passed."""
        if self._min_delay <= 0:
            return time.monotonic() < deadline
        with self._lock:
            now = time.monotonic()
            if now >= deadline:
                return False
            sleep_for = self._next_allowed - now
            if sleep_for > 0:
                if now + sleep_for >= deadline:
                    return False
                self._next_allowed = now + sleep_for + self._min_delay
            else:
                self._next_allowed = now + self._min_delay
        if sleep_for > 0:
            time.sleep(sleep_for)
        return time.monotonic() < deadline


def _interleave_batches(batches: Sequence[Sequence[JobOpportunity]], limit: Optional[int] = None) -> List[JobOpportunity]:
    out: List[JobOpportunity] = []
    max_len = max((len(b) for b in batches), default=0)
    for idx in range(max_len):
        for batch in batches:
            if idx < len(batch):
                out.append(batch[idx])
                if limit is not None and len(out) >= limit:
                    return out
    return out


def run_ats_provider_scan(
    provider: str,
    registry: BoardRegistry,
    query_roles: Optional[Sequence[str]] = None,
    boards_per_provider: int = 40,
    mode: str = "sequential",
    seed: Optional[str] = None,
    save_state: bool = True,
    sync_catalog: bool = True,
    force_sync: bool = False,
    catalog_max_age_days: int = 7,
    fetcher: Optional[Callable[[str, int, int], Tuple[int, bytes]]] = None,
    wall_clock_cap: Optional[float] = None,
    min_delay_override: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Tuple[List[JobOpportunity], Dict[str, Any]]:
    """
    Executes a bounded, polite, health-tracked scan for a single ATS provider.
    Returns (title_matched_opportunities, telemetry_dict).
    """
    prov = provider.strip().casefold()
    profile = ATS_PROVIDER_PROFILES[prov]
    fetch_fn = fetcher or default_ats_fetch
    started = time.monotonic()
    cap = float(wall_clock_cap) if wall_clock_cap is not None else profile.wall_clock_cap_sec
    deadline = started + cap
    min_delay = profile.min_delay_sec if min_delay_override is None else min_delay_override
    pacer = _RatePacer(min_delay)

    sync_stats = {"fetched_sources": 0, "parsed": 0, "added": 0, "skipped": 1}
    if sync_catalog:
        sync_stats = sync_provider_catalog(
            registry=registry,
            provider=prov,
            force=force_sync,
            max_age_days=catalog_max_age_days,
            fetcher=fetch_fn,
            now=now,
        )

    planned_batch = registry.select_batch(
        provider=prov,
        batch_size=boards_per_provider,
        mode=mode,
        seed=seed,
        now=now,
    )

    telemetry: Dict[str, Any] = {
        "provider": prov,
        "mode": mode,
        "catalog_total": len(registry.data["providers"][prov]["boards"]),
        "catalog_sync_added": sync_stats.get("added", 0),
        "planned": len(planned_batch),
        "scanned": 0,
        "live_200": 0,
        "empty_200": 0,
        "failed_404": 0,
        "rate_limited": 0,
        "errors": 0,
        "total_jobs_seen": 0,
        "title_matched": 0,
        "eligible": 0,
        "stopped_reason": "completed",
        "elapsed_sec": 0.0,
    }

    if not planned_batch:
        telemetry["elapsed_sec"] = round(time.monotonic() - started, 2)
        return [], telemetry

    stop_event = threading.Event()
    stop_reason_holder = ["completed"]

    def _scan_one(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if stop_event.is_set() or time.monotonic() >= deadline:
            if not stop_event.is_set():
                stop_reason_holder[0] = "wall_clock_cap"
                stop_event.set()
            return None
        if not pacer.wait(deadline):
            stop_reason_holder[0] = "wall_clock_cap"
            stop_event.set()
            return None

        slug = item["slug"]
        company = item["company"]
        rec = item.get("record", {})
        rekey_slug: Optional[str] = None
        all_postings: List[JobOpportunity] = []
        http_status = 0

        try:
            if prov == "smartrecruiters":
                for page_idx in range(SMARTRECRUITERS_MAX_PAGES):
                    if stop_event.is_set() or time.monotonic() >= deadline:
                        break
                    if page_idx > 0 and not pacer.wait(deadline):
                        break
                    url = build_board_url(prov, slug, offset=page_idx * SMARTRECRUITERS_PAGE_SIZE)
                    http_status, body = fetch_fn(url, profile.request_timeout_sec, ATS_MAX_RESPONSE_BYTES)
                    if http_status == 429:
                        stop_reason_holder[0] = "rate_limited_429"
                        stop_event.set()
                        break
                    if http_status != 200 or not body:
                        break
                    page_jobs, total_found = parse_smartrecruiters_list(slug, company, body)
                    all_postings.extend(page_jobs)
                    if not page_jobs or (page_idx + 1) * SMARTRECRUITERS_PAGE_SIZE >= total_found:
                        break

                matched_jobs = filter_role_matches(all_postings, query_roles)
                # Hydrate descriptions only for title-matched postings (<=15 per board)
                if http_status == 200 and matched_jobs:
                    for opp in matched_jobs[:SMARTRECRUITERS_MAX_DETAIL_FETCHES]:
                        if stop_event.is_set() or time.monotonic() >= deadline:
                            break
                        if not pacer.wait(deadline):
                            break
                        hydrate_smartrecruiters_detail(opp, fetch_fn, timeout=profile.request_timeout_sec)
            else:
                url = build_board_url(prov, slug)
                http_status, body = fetch_fn(url, profile.request_timeout_sec, ATS_MAX_RESPONSE_BYTES)

                # Lever US -> EU one-time fallback for bare unverified slugs on first 404
                if (
                    prov == "lever"
                    and http_status == 404
                    and not slug.casefold().startswith("eu:")
                    and rec.get("status") == "unverified"
                    and not stop_event.is_set()
                    and pacer.wait(deadline)
                ):
                    eu_slug = f"eu:{slug}"
                    eu_status, eu_body = fetch_fn(
                        build_board_url("lever", eu_slug),
                        profile.request_timeout_sec,
                        ATS_MAX_RESPONSE_BYTES,
                    )
                    if eu_status == 200 and eu_body:
                        http_status = 200
                        body = eu_body
                        rekey_slug = eu_slug
                    elif eu_status == 429:
                        http_status = 429

                if http_status == 429:
                    stop_reason_holder[0] = "rate_limited_429"
                    stop_event.set()
                    matched_jobs = []
                elif http_status == 200 and body:
                    all_postings = parse_provider_postings(prov, rekey_slug or slug, company, body)
                    matched_jobs = filter_role_matches(all_postings, query_roles)
                else:
                    matched_jobs = []
        except (ValueError, ET.ParseError, UnicodeDecodeError, KeyError, TypeError) as exc:
            logger.debug("%s board '%s' parse error: %s", prov, slug, exc)
            http_status = http_status if http_status not in (0, 200) else 500
            matched_jobs = []

        eligible_count = 0
        for opp in matched_jobs:
            elig = evaluate_opportunity_eligibility(opp)
            if elig.is_eligible:
                eligible_count += 1

        return {
            "item": item,
            "slug": slug,
            "rekey_slug": rekey_slug,
            "http_status": http_status,
            "job_count": len(all_postings),
            "matched_jobs": matched_jobs,
            "eligible_count": eligible_count,
        }

    # Execute boards with per-provider concurrency cap
    ordered_outcomes: List[Dict[str, Any]] = []
    if profile.max_workers <= 1:
        for item in planned_batch:
            res = _scan_one(item)
            if res is None:
                break
            ordered_outcomes.append(res)
            if stop_event.is_set():
                break
    else:
        with ThreadPoolExecutor(max_workers=profile.max_workers) as pool:
            # Submit in small waves equal to max_workers so circuit-breaker/timeout stops promptly
            idx = 0
            while idx < len(planned_batch) and not stop_event.is_set() and time.monotonic() < deadline:
                wave = planned_batch[idx : idx + profile.max_workers]
                idx += len(wave)
                futs = [pool.submit(_scan_one, item) for item in wave]
                for fut in futs:
                    res = fut.result()
                    if res is not None:
                        ordered_outcomes.append(res)

    attempted_items: List[Dict[str, Any]] = []
    matched_by_board: List[List[JobOpportunity]] = []

    for outcome in ordered_outcomes:
        item = outcome["item"]
        if outcome["rekey_slug"]:
            item = dict(item)
            item["final_slug"] = outcome["rekey_slug"]
        attempted_items.append(item)

        st = outcome["http_status"]
        j_cnt = outcome["job_count"]
        m_jobs = outcome["matched_jobs"]
        e_cnt = outcome["eligible_count"]

        telemetry["scanned"] += 1
        telemetry["total_jobs_seen"] += j_cnt
        telemetry["title_matched"] += len(m_jobs)
        telemetry["eligible"] += e_cnt

        if st == 200:
            if j_cnt > 0:
                telemetry["live_200"] += 1
            else:
                telemetry["empty_200"] += 1
        elif st in (404, 410):
            telemetry["failed_404"] += 1
        elif st == 429:
            telemetry["rate_limited"] += 1
        else:
            telemetry["errors"] += 1

        if m_jobs:
            matched_by_board.append(m_jobs)

        if save_state:
            registry.commit_attempt(
                provider=prov,
                slug=outcome["slug"],
                http_status=st,
                job_count=j_cnt,
                match_count=len(m_jobs),
                eligible_count=e_cnt,
                now=now,
                rekey_slug=outcome["rekey_slug"],
            )

    if save_state and attempted_items:
        registry.advance_rotation(
            provider=prov,
            attempted_items=attempted_items,
            mode=mode,
            seed=seed,
            now=now,
        )

    telemetry["stopped_reason"] = stop_reason_holder[0]
    telemetry["elapsed_sec"] = round(time.monotonic() - started, 2)
    interleaved = _interleave_batches(matched_by_board)
    return interleaved, telemetry


def run_multi_ats_discovery(
    providers: Sequence[str] = SUPPORTED_ATS_PROVIDERS,
    registry_path: Optional[Path] = None,
    curated_path: Optional[Path] = None,
    env_boards_by_provider: Optional[Dict[str, Sequence[str]]] = None,
    query_roles: Optional[Sequence[str]] = None,
    boards_per_provider: int = 40,
    boards_by_provider: Optional[Dict[str, int]] = None,
    mode: str = "sequential",
    seed: Optional[str] = None,
    save_state: bool = True,
    sync_catalog: bool = True,
    force_sync: bool = False,
    catalog_max_age_days: int = 7,
    fetcher: Optional[Callable[[str, int, int], Tuple[int, bytes]]] = None,
    wall_clock_cap_override: Optional[float] = None,
    min_delay_override: Optional[float] = None,
    limit: int = 2000,
    now: Optional[datetime] = None,
) -> Tuple[List[JobOpportunity], Dict[str, Dict[str, Any]]]:
    """
    Runs cross-company discovery across all requested ATS providers concurrently,
    persists updated board health and rotation cursors atomically, and returns
    (interleaved_opportunities, per_provider_telemetry).
    """
    active_providers = [p.strip().casefold() for p in providers if p and p.strip().casefold() in SUPPORTED_ATS_PROVIDERS]
    if not active_providers:
        return [], {}

    registry = BoardRegistry.load(path=registry_path or DEFAULT_REGISTRY_PATH)
    registry.bootstrap_curated(
        curated_path=curated_path,
        env_boards_by_provider=env_boards_by_provider,
        now=now,
    )

    # Sync catalogs sequentially/quickly before spawning parallel provider scans so registry dicts aren't mutated concurrently during setup
    if sync_catalog:
        for prov in active_providers:
            sync_provider_catalog(
                registry=registry,
                provider=prov,
                force=force_sync,
                max_age_days=catalog_max_age_days,
                fetcher=fetcher,
                now=now,
            )

    provider_batches: Dict[str, List[JobOpportunity]] = {}
    telemetry_by_provider: Dict[str, Dict[str, Any]] = {}

    # Each provider mutates only its own registry.data["providers"][prov] subtree
    with ThreadPoolExecutor(max_workers=min(len(active_providers), 6)) as outer_pool:
        future_map = {
            outer_pool.submit(
                run_ats_provider_scan,
                provider=prov,
                registry=registry,
                query_roles=query_roles,
                boards_per_provider=int((boards_by_provider or {}).get(prov, boards_per_provider)),
                mode=mode,
                seed=seed,
                save_state=save_state,
                sync_catalog=False,  # already synced above
                fetcher=fetcher,
                wall_clock_cap=wall_clock_cap_override,
                min_delay_override=min_delay_override,
                now=now,
            ): prov
            for prov in active_providers
        }
        for fut in as_completed(future_map):
            prov = future_map[fut]
            try:
                jobs, tel = fut.result()
                provider_batches[prov] = jobs
                telemetry_by_provider[prov] = tel
            except Exception as exc:
                logger.warning("ATS provider '%s' scan failed: %s", prov, exc)
                provider_batches[prov] = []
                telemetry_by_provider[prov] = {
                    "provider": prov,
                    "mode": mode,
                    "catalog_total": len(registry.data["providers"][prov]["boards"]),
                    "scanned": 0,
                    "live_200": 0,
                    "empty_200": 0,
                    "failed_404": 0,
                    "rate_limited": 0,
                    "errors": 1,
                    "title_matched": 0,
                    "eligible": 0,
                    "stopped_reason": f"error:{type(exc).__name__}",
                    "elapsed_sec": 0.0,
                }

    if save_state:
        registry.save()

    ordered_batches = [provider_batches.get(p, []) for p in active_providers]
    interleaved = _interleave_batches(ordered_batches, limit=limit)
    ordered_telemetry = {p: telemetry_by_provider[p] for p in active_providers if p in telemetry_by_provider}
    return interleaved, ordered_telemetry
