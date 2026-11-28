"""
MIT-Licensed Open ATS Tenant Catalog Synchronization.
Module: discovery.catalog_sync

Downloads and merges verified, MIT-licensed public company-board slug catalogs
from GitHub (kalil0321/ats-scrapers CSVs + Feashliaa/job-board-aggregator JSONs)
into the persisted BoardRegistry with 7-day cadence caching and graceful offline/
network-failure degradation.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from discovery.board_registry import (
    BoardRegistry,
    SUPPORTED_ATS_PROVIDERS,
    validate_slug,
)

logger = logging.getLogger(__name__)

CATALOG_USER_AGENT = "CareerAutomation/1.0 (+https://nice-major.github.io/Nice-Major/; ATSCatalogSync)"
MAX_CATALOG_BYTES = 8 * 1024 * 1024

CATALOG_SOURCES: Dict[str, List[Dict[str, str]]] = {
    "greenhouse": [
        {
            "source_tag": "kalil_csv",
            "format": "kalil_csv",
            "url": "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/greenhouse.csv",
        },
        {
            "source_tag": "feashliaa_json",
            "format": "feashliaa_json",
            "url": "https://raw.githubusercontent.com/Feashliaa/job-board-aggregator/main/data/greenhouse_companies.json",
        },
    ],
    "lever": [
        {
            "source_tag": "kalil_csv",
            "format": "kalil_csv",
            "url": "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/lever.csv",
        },
        {
            "source_tag": "feashliaa_json",
            "format": "feashliaa_json",
            "url": "https://raw.githubusercontent.com/Feashliaa/job-board-aggregator/main/data/lever_companies.json",
        },
    ],
    "ashby": [
        {
            "source_tag": "kalil_csv",
            "format": "kalil_csv",
            "url": "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/ashby.csv",
        },
        {
            "source_tag": "feashliaa_json",
            "format": "feashliaa_json",
            "url": "https://raw.githubusercontent.com/Feashliaa/job-board-aggregator/main/data/ashby_companies.json",
        },
    ],
    "smartrecruiters": [
        {
            "source_tag": "kalil_csv",
            "format": "kalil_csv",
            "url": "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/smartrecruiters.csv",
        },
    ],
    "workable": [
        {
            "source_tag": "kalil_csv",
            "format": "kalil_csv",
            "url": "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/workable.csv",
        },
    ],
    "personio": [
        {
            "source_tag": "kalil_csv",
            "format": "kalil_csv",
            "url": "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/personio.csv",
        },
    ],
}


def default_http_fetch(url: str, timeout: int = 15, max_bytes: int = MAX_CATALOG_BYTES) -> Tuple[int, bytes]:
    """Fetches a catalog URL via stdlib urllib, returning (http_status, body_bytes)."""
    req = Request(
        url,
        headers={
            "User-Agent": CATALOG_USER_AGENT,
            "Accept": "text/csv, application/json, text/plain, */*",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), resp.read(max_bytes)
    except HTTPError as exc:
        return exc.code, b""
    except (URLError, OSError, Exception) as exc:
        logger.debug("Catalog fetch failed for %s: %s", url, exc)
        return 0, b""


def parse_kalil_csv(provider: str, csv_text: str) -> List[Tuple[str, str]]:
    """
    Parses kalil0321/ats-scrapers CSV format (`name,slug,url` or legacy `name,url`).
    Detects EU Lever boards (`jobs.eu.lever.co`) from the URL column automatically.
    Returns list of (canonical_slug, company_name).
    """
    if not csv_text or not isinstance(csv_text, str):
        return []
    prov = provider.strip().casefold()
    results: List[Tuple[str, str]] = []
    seen = set()

    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        raw_slug = str(row.get("slug") or "").strip()
        raw_url = str(row.get("url") or "").strip()

        # Legacy 2-column fallback where url holds a bare slug
        if not raw_slug and raw_url and "://" not in raw_url:
            raw_slug = raw_url

        if not raw_slug:
            continue

        # Detect EU Lever boards directly from canonical URL (zero extra HTTP calls)
        if prov == "lever" and "jobs.eu.lever.co" in raw_url.lower() and not raw_slug.lower().startswith("eu:"):
            raw_slug = f"eu:{raw_slug}"

        valid = validate_slug(prov, raw_slug)
        if not valid:
            continue
        key = valid.casefold()
        if key in seen:
            continue
        seen.add(key)
        company = name or (valid[3:] if valid.startswith("eu:") else valid)
        results.append((valid, company))

    return results


def parse_feashliaa_json(provider: str, json_text: str) -> List[Tuple[str, str]]:
    """
    Parses Feashliaa/job-board-aggregator JSON slug list (`["slug1", "slug2", ...]`).
    Returns list of (canonical_slug, company_name).
    """
    if not json_text or not isinstance(json_text, str):
        return []
    prov = provider.strip().casefold()
    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []

    results: List[Tuple[str, str]] = []
    seen = set()
    for item in payload:
        if not isinstance(item, str):
            continue
        valid = validate_slug(prov, item)
        if not valid:
            continue
        key = valid.casefold()
        if key in seen:
            continue
        seen.add(key)
        results.append((valid, valid))
    return results


def sync_provider_catalog(
    registry: BoardRegistry,
    provider: str,
    force: bool = False,
    max_age_days: int = 7,
    fetcher: Optional[Callable[[str, int, int], Tuple[int, bytes]]] = None,
    timeout: int = 15,
    now: Optional[datetime] = None,
) -> Dict[str, int]:
    """
    Synchronizes MIT-licensed slug catalogs for a single ATS provider into `registry`.
    Skips network calls when catalog was synced within `max_age_days` unless `force=True`.
    """
    prov = provider.strip().casefold()
    if prov not in SUPPORTED_ATS_PROVIDERS:
        return {"fetched_sources": 0, "parsed": 0, "added": 0, "skipped": 1}

    if not force and not registry.catalog_needs_sync(prov, max_age_days=max_age_days, now=now):
        return {"fetched_sources": 0, "parsed": 0, "added": 0, "skipped": 1}

    fetch_fn = fetcher or default_http_fetch
    sources = CATALOG_SOURCES.get(prov, [])
    fetched_sources = 0
    total_parsed = 0
    total_added = 0

    for spec in sources:
        status, body = fetch_fn(spec["url"], timeout, MAX_CATALOG_BYTES)
        if status != 200 or not body:
            logger.warning("ATS catalog sync for %s (%s) returned HTTP %s.", prov, spec["source_tag"], status)
            continue

        text = body.decode("utf-8", errors="replace")
        if spec["format"] == "kalil_csv":
            entries = parse_kalil_csv(prov, text)
        else:
            entries = parse_feashliaa_json(prov, text)

        if not entries:
            continue

        fetched_sources += 1
        total_parsed += len(entries)
        for slug, company in entries:
            if registry.upsert_board(prov, slug, company=company, source=spec["source_tag"], now=now):
                total_added += 1

    if fetched_sources > 0:
        registry.mark_catalog_synced(prov, now=now)
        logger.info(
            "Synced %s catalog from %d source(s): %d slugs parsed, %d newly added.",
            prov,
            fetched_sources,
            total_parsed,
            total_added,
        )

    return {
        "fetched_sources": fetched_sources,
        "parsed": total_parsed,
        "added": total_added,
        "skipped": 0,
    }


def sync_all_catalogs(
    registry: BoardRegistry,
    providers: Sequence[str] = SUPPORTED_ATS_PROVIDERS,
    force: bool = False,
    max_age_days: int = 7,
    fetcher: Optional[Callable[[str, int, int], Tuple[int, bytes]]] = None,
    timeout: int = 15,
    now: Optional[datetime] = None,
) -> Dict[str, Dict[str, int]]:
    """Synchronizes catalogs across all requested ATS providers."""
    summary: Dict[str, Dict[str, int]] = {}
    for prov in providers:
        if prov in SUPPORTED_ATS_PROVIDERS:
            summary[prov] = sync_provider_catalog(
                registry=registry,
                provider=prov,
                force=force,
                max_age_days=max_age_days,
                fetcher=fetcher,
                timeout=timeout,
                now=now,
            )
    return summary
