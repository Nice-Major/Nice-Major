"""
Persisted, Rebuildable Cross-Company ATS Board Registry & Fair Rotation Engine.
Module: discovery.board_registry

Maintains a self-growing, health-tracked registry of public ATS board identifiers
across Greenhouse, Lever, Ashby, SmartRecruiters, Workable, and Personio.
Supports both sequential (round-robin cursor) and fair seeded-random (cycle without
replacement) traversal, LRU priority scheduling for curated and geo-eligible boards,
exponential failure backoff, and atomic state persistence.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

SUPPORTED_ATS_PROVIDERS: Tuple[str, ...] = (
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
    "personio",
)

DEFAULT_REGISTRY_PATH: Path = (
    Path(__file__).resolve().parent.parent / "output" / "state" / "ats_board_registry.json"
)
CURATED_BOARDS_PATH: Path = (
    Path(__file__).resolve().parent.parent / "data" / "company-boards.json"
)

RESERVED_SLUGS = frozenset({
    "embed",
    "api",
    "assets",
    "static",
    "search",
    "jobs",
    "careers",
    "j",
    "meeting",
    "b",
    "js",
    "css",
    "apply",
    "login",
    "logout",
    "signin",
    "signup",
    "admin",
    "robots.txt",
    "sitemap.xml",
    "favicon.ico",
    "health",
    "status",
    "privacy",
    "terms",
    "help",
    "support",
    "blog",
    "about",
    "contact",
    "xml",
    "v0",
    "v1",
    "widget",
    "accounts",
    "companies",
    "postings",
    "boards",
})

_GENERIC_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_HOSTNAME_SLUG_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _utc_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def validate_slug(provider: str, raw_slug: str) -> Optional[str]:
    """
    Validates and normalizes a board slug for the given ATS provider.
    Returns canonical slug string or None if invalid/reserved.
    """
    prov = (provider or "").strip().casefold()
    if prov not in SUPPORTED_ATS_PROVIDERS:
        return None
    if not raw_slug or not isinstance(raw_slug, str):
        return None

    slug = raw_slug.strip().strip("/")
    if not slug or len(slug) > 103:
        return None

    prefix = ""
    base = slug
    if prov == "lever" and slug.casefold().startswith("eu:"):
        prefix = "eu:"
        base = slug[3:].strip()
        if not base:
            return None

    if base.casefold() in RESERVED_SLUGS:
        return None

    if prov == "personio":
        if not _HOSTNAME_SLUG_RE.fullmatch(base):
            return None
        return base.lower()

    if not _GENERIC_SLUG_RE.fullmatch(base):
        return None

    # Preserve exact API casing for SmartRecruiters; normalize Lever eu: prefix cleanly
    return f"{prefix}{base}"


def slug_key(slug: str) -> str:
    """Case-insensitive canonical lookup key within a provider's board map."""
    return slug.strip().casefold()


def extract_ats_board_from_url(url: str) -> Optional[Tuple[str, str]]:
    """
    Extracts (provider, canonical_slug) from a public ATS job or career-board URL.
    Returns None if the URL does not match a supported ATS host or has a reserved path.
    """
    if not url or not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None

    host = parsed.netloc.lower().split(":")[0]
    path_parts = [part for part in parsed.path.split("/") if part]

    # Greenhouse: boards.greenhouse.io/{slug}, job-boards.greenhouse.io/{slug}, embed?for={slug}
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"}:
        if path_parts and path_parts[0].lower() == "embed":
            for_values = parse_qs(parsed.query).get("for", [])
            if for_values:
                valid = validate_slug("greenhouse", for_values[0])
                if valid:
                    return ("greenhouse", valid)
            return None
        if path_parts:
            valid = validate_slug("greenhouse", path_parts[0])
            if valid:
                return ("greenhouse", valid)
        return None

    # Lever: jobs.lever.co/{slug} or jobs.eu.lever.co/{slug}
    if host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        if path_parts:
            candidate = f"eu:{path_parts[0]}" if host == "jobs.eu.lever.co" else path_parts[0]
            valid = validate_slug("lever", candidate)
            if valid:
                return ("lever", valid)
        return None

    # Ashby: jobs.ashbyhq.com/{slug}
    if host == "jobs.ashbyhq.com":
        if path_parts:
            valid = validate_slug("ashby", path_parts[0])
            if valid:
                return ("ashby", valid)
        return None

    # SmartRecruiters: jobs.smartrecruiters.com/{slug} or careers.smartrecruiters.com/{slug}
    if host in {"jobs.smartrecruiters.com", "careers.smartrecruiters.com"}:
        if path_parts:
            valid = validate_slug("smartrecruiters", path_parts[0])
            if valid:
                return ("smartrecruiters", valid)
        return None

    # Workable: apply.workable.com/{slug} (skip /j/{shortcode})
    if host == "apply.workable.com":
        if path_parts:
            valid = validate_slug("workable", path_parts[0])
            if valid:
                return ("workable", valid)
        return None

    # Personio: {slug}.jobs.personio.com or {slug}.jobs.personio.de
    for suffix in (".jobs.personio.com", ".jobs.personio.de"):
        if host.endswith(suffix):
            sub = host[: -len(suffix)]
            if "." not in sub:
                valid = validate_slug("personio", sub)
                if valid:
                    return ("personio", valid)
            return None

    return None


def _empty_provider_state() -> Dict[str, Any]:
    return {
        "rotation": {
            "sequential_cursor": 0,
            "random_cycle_seed": "",
            "random_visited_slugs": [],
            "cycle_number": 1,
        },
        "boards": {},
    }


def _empty_registry_data() -> Dict[str, Any]:
    return {
        "schema_version": 1,
        "catalog_last_synced_at": {},
        "providers": {p: _empty_provider_state() for p in SUPPORTED_ATS_PROVIDERS},
    }


class BoardRegistry:
    """
    Persisted, cache-eviction-resilient registry of ATS company boards with
    fair sequential/random rotation and adaptive health backoff.
    """

    def __init__(self, path: Optional[Path] = None, data: Optional[Dict[str, Any]] = None) -> None:
        self.path = Path(path) if path else DEFAULT_REGISTRY_PATH
        self.data: Dict[str, Any] = data if isinstance(data, dict) else _empty_registry_data()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        if not isinstance(self.data, dict):
            self.data = _empty_registry_data()
        self.data.setdefault("schema_version", 1)
        if not isinstance(self.data.get("catalog_last_synced_at"), dict):
            self.data["catalog_last_synced_at"] = {}
        providers = self.data.setdefault("providers", {})
        if not isinstance(providers, dict):
            providers = {}
            self.data["providers"] = providers
        for prov in SUPPORTED_ATS_PROVIDERS:
            pstate = providers.get(prov)
            if not isinstance(pstate, dict):
                pstate = _empty_provider_state()
                providers[prov] = pstate
            rot = pstate.get("rotation")
            if not isinstance(rot, dict):
                rot = _empty_provider_state()["rotation"]
                pstate["rotation"] = rot
            rot.setdefault("sequential_cursor", 0)
            rot.setdefault("random_cycle_seed", "")
            if not isinstance(rot.get("random_visited_slugs"), list):
                rot["random_visited_slugs"] = []
            rot.setdefault("cycle_number", 1)
            if not isinstance(pstate.get("boards"), dict):
                pstate["boards"] = {}

    @classmethod
    def load(cls, path: Optional[Path] = None) -> BoardRegistry:
        target = Path(path) if path else DEFAULT_REGISTRY_PATH
        if not target.is_file():
            return cls(path=target)
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema_version") != 1:
                logger.warning("ATS board registry at %s has unexpected format; rebuilding cleanly.", target)
                return cls(path=target)
            return cls(path=target, data=raw)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Unable to read ATS board registry at %s (%s); rebuilding cleanly.", target, exc)
            return cls(path=target)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(self.data, separators=(",", ":"), sort_keys=True),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.path)

    def _provider_state(self, provider: str) -> Dict[str, Any]:
        prov = provider.strip().casefold()
        if prov not in SUPPORTED_ATS_PROVIDERS:
            raise ValueError(f"Unsupported ATS provider: {provider}")
        self._ensure_schema()
        return self.data["providers"][prov]

    def upsert_board(
        self,
        provider: str,
        slug: str,
        company: str = "",
        source: str = "catalog",
        now: Optional[datetime] = None,
    ) -> bool:
        """
        Inserts or updates a board record. Returns True if newly added, False if updated/invalid.
        """
        valid = validate_slug(provider, slug)
        if not valid:
            return False
        prov = provider.strip().casefold()
        boards = self._provider_state(prov)["boards"]
        key = slug_key(valid)
        display_company = (company or "").strip() or (valid[3:] if valid.startswith("eu:") else valid)
        now_iso = _iso(_utc_now(now))

        existing = boards.get(key)
        if existing is None:
            boards[key] = {
                "slug": valid,
                "company": display_company,
                "sources": [source] if source else [],
                "status": "unverified",
                "consecutive_failures": 0,
                "last_http_status": 0,
                "job_count": 0,
                "match_count": 0,
                "eligible_count": 0,
                "consecutive_zero_eligible": 0,
                "discovered_at": now_iso,
                "last_checked_at": "",
                "next_due_at": "",
            }
            return True

        # Update metadata conservatively without wiping health/rotation state
        sources = existing.setdefault("sources", [])
        if source and source not in sources:
            sources.append(source)
        # Prefer richer company display names over bare slugs
        if company and company.strip() and existing.get("company", "").casefold() == existing.get("slug", "").casefold():
            existing["company"] = company.strip()
        # Preserve exact API casing if incoming source is curated/env/kalil_csv
        if source in {"curated", "env", "kalil_csv"} and valid != existing.get("slug"):
            existing["slug"] = valid
        # If explicitly re-added via curated/env, un-archive it
        if source in {"curated", "env"} and existing.get("status") == "archived":
            existing["status"] = "unverified"
            existing["consecutive_failures"] = 0
            existing["next_due_at"] = ""
        return False

    def bootstrap_curated(
        self,
        curated_path: Optional[Path] = None,
        env_boards_by_provider: Optional[Dict[str, Sequence[str]]] = None,
        now: Optional[datetime] = None,
    ) -> int:
        """Seeds the registry with curated company-boards.json entries and optional env overrides."""
        added = 0
        cpath = Path(curated_path) if curated_path else CURATED_BOARDS_PATH
        if cpath.is_file():
            try:
                catalog = json.loads(cpath.read_text(encoding="utf-8"))
                sources = catalog.get("sources", {}) if isinstance(catalog, dict) else {}
                if isinstance(sources, dict):
                    for prov in SUPPORTED_ATS_PROVIDERS:
                        entries = sources.get(prov, [])
                        if not isinstance(entries, list):
                            continue
                        for entry in entries:
                            if not isinstance(entry, dict):
                                continue
                            board = str(entry.get("board", "")).strip()
                            company = str(entry.get("company", "")).strip()
                            if self.upsert_board(prov, board, company=company, source="curated", now=now):
                                added += 1
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Could not read curated seed catalog at %s: %s", cpath, exc)

        if env_boards_by_provider:
            for prov, raw_slugs in env_boards_by_provider.items():
                if prov not in SUPPORTED_ATS_PROVIDERS:
                    continue
                for raw in raw_slugs:
                    cleaned = str(raw or "").strip()
                    if not cleaned:
                        continue
                    comp = cleaned[3:] if prov == "lever" and cleaned.casefold().startswith("eu:") else cleaned
                    if self.upsert_board(prov, cleaned, company=comp, source="env", now=now):
                        added += 1
        return added

    def harvest_from_opportunities(
        self,
        opportunities: Iterable[Any],
        now: Optional[datetime] = None,
    ) -> int:
        """Opportunistically extracts ATS board slugs from URLs returned by other public feeds."""
        added = 0
        for opp in opportunities:
            if opp is None:
                continue
            url = opp.get("url", "") if isinstance(opp, dict) else getattr(opp, "url", "")
            company = opp.get("company", "") if isinstance(opp, dict) else getattr(opp, "company", "")
            extracted = extract_ats_board_from_url(str(url or ""))
            if not extracted:
                continue
            prov, slug = extracted
            if self.upsert_board(prov, slug, company=str(company or ""), source="feed_url", now=now):
                added += 1
        return added

    def catalog_needs_sync(
        self,
        provider: str,
        max_age_days: int = 7,
        now: Optional[datetime] = None,
    ) -> bool:
        prov = provider.strip().casefold()
        boards = self._provider_state(prov)["boards"]
        has_catalog_entries = any(
            any(src in {"kalil_csv", "feashliaa_json"} for src in rec.get("sources", []))
            for rec in boards.values()
        )
        if not has_catalog_entries:
            return True
        last_synced = _parse_iso(self.data.get("catalog_last_synced_at", {}).get(prov))
        if last_synced is None:
            return True
        return (_utc_now(now) - last_synced) >= timedelta(days=max(1, max_age_days))

    def mark_catalog_synced(self, provider: str, now: Optional[datetime] = None) -> None:
        prov = provider.strip().casefold()
        self.data.setdefault("catalog_last_synced_at", {})[prov] = _iso(_utc_now(now))

    @staticmethod
    def _is_priority(record: Dict[str, Any]) -> bool:
        sources = record.get("sources", [])
        if "curated" in sources or "env" in sources:
            return True
        return int(record.get("eligible_count", 0) or 0) > 0

    @staticmethod
    def _is_due(record: Dict[str, Any], now_dt: datetime) -> bool:
        if record.get("status") == "archived":
            return False
        next_due = _parse_iso(record.get("next_due_at"))
        if next_due is None:
            return True
        return now_dt >= next_due

    def select_batch(
        self,
        provider: str,
        batch_size: int = 40,
        mode: str = "sequential",
        seed: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        Selects a fair batch of due boards for the provider:
        - Up to 20% priority pool (curated/env or eligible_count > 0), LRU by last_checked_at.
        - Remaining >=80% exploration pool via sequential cursor or seeded-random cycle.

        Does NOT mutate cursors; call advance_rotation() with actually attempted slugs
        after fetching so mid-batch cutoffs never skip unattempted boards.
        """
        if batch_size <= 0:
            return []
        prov = provider.strip().casefold()
        pstate = self._provider_state(prov)
        boards: Dict[str, Dict[str, Any]] = pstate["boards"]
        if not boards:
            return []

        now_dt = _utc_now(now)
        rot = pstate["rotation"]
        normalized_mode = (mode or "sequential").strip().casefold()
        if normalized_mode not in {"sequential", "random"}:
            normalized_mode = "sequential"

        all_keys = sorted(boards.keys())
        priority_due: List[Tuple[str, Dict[str, Any]]] = []
        explore_keys: List[str] = []

        for key in all_keys:
            rec = boards[key]
            if not self._is_due(rec, now_dt):
                continue
            if self._is_priority(rec):
                priority_due.append((key, rec))
            else:
                explore_keys.append(key)

        # 1. Priority slice (<=20% of batch_size, LRU by last_checked_at)
        priority_cap = max(1, batch_size // 5) if batch_size >= 5 else (1 if priority_due else 0)
        priority_due.sort(key=lambda item: (item[1].get("last_checked_at") or "", item[0]))
        selected: List[Dict[str, Any]] = []
        selected_keys = set()

        for key, rec in priority_due[:priority_cap]:
            selected.append({
                "key": key,
                "slug": rec["slug"],
                "company": rec["company"],
                "pool": "priority",
                "ring_index": None,
                "record": rec,
            })
            selected_keys.add(key)

        # Remaining slots for exploration (plus overflow priority boards if exploration is small)
        remaining = batch_size - len(selected)
        if remaining <= 0:
            return selected

        # Include any unselected due priority boards at the end of exploration only if exploration alone can't fill batch
        fallback_priority = [k for k, _ in priority_due[priority_cap:]]

        if normalized_mode == "sequential":
            ring_len = len(all_keys)
            start_idx = int(rot.get("sequential_cursor", 0) or 0) % ring_len
            explore_set = set(explore_keys)
            for offset in range(ring_len):
                if len(selected) >= batch_size:
                    break
                idx = (start_idx + offset) % ring_len
                key = all_keys[idx]
                if key in selected_keys or key not in explore_set:
                    continue
                rec = boards[key]
                selected.append({
                    "key": key,
                    "slug": rec["slug"],
                    "company": rec["company"],
                    "pool": "exploration",
                    "ring_index": idx,
                    "record": rec,
                })
                selected_keys.add(key)
        else:
            # Seeded-random cycle without replacement
            cycle_num = int(rot.get("cycle_number", 1) or 1)
            cycle_seed = seed or rot.get("random_cycle_seed") or now_dt.date().isoformat()
            visited = set(rot.get("random_visited_slugs", []))

            def _ordered_cycle(c_seed: str, c_num: int) -> List[str]:
                order = list(all_keys)
                rng = random.Random(f"{c_seed}:{prov}:{c_num}")
                rng.shuffle(order)
                return order

            explore_set = set(explore_keys)
            unvisited_order = [
                k for k in _ordered_cycle(str(cycle_seed), cycle_num)
                if k in explore_set and k not in visited and k not in selected_keys
            ]

            for key in unvisited_order:
                if len(selected) >= batch_size:
                    break
                rec = boards[key]
                selected.append({
                    "key": key,
                    "slug": rec["slug"],
                    "company": rec["company"],
                    "pool": "exploration",
                    "ring_index": None,
                    "cycle_number": cycle_num,
                    "cycle_seed": str(cycle_seed),
                    "record": rec,
                })
                selected_keys.add(key)

            # If current random cycle exhausted before filling batch, wrap cleanly into next cycle
            if len(selected) < batch_size and explore_set:
                next_cycle = cycle_num + 1
                next_seed = seed or now_dt.date().isoformat()
                for key in _ordered_cycle(str(next_seed), next_cycle):
                    if len(selected) >= batch_size:
                        break
                    if key not in explore_set or key in selected_keys:
                        continue
                    rec = boards[key]
                    selected.append({
                        "key": key,
                        "slug": rec["slug"],
                        "company": rec["company"],
                        "pool": "exploration",
                        "ring_index": None,
                        "cycle_number": next_cycle,
                        "cycle_seed": str(next_seed),
                        "wrapped_cycle": True,
                        "record": rec,
                    })
                    selected_keys.add(key)

        # Fill any leftover slots with overflow due priority boards so small catalogs stay utilized
        for key in fallback_priority:
            if len(selected) >= batch_size:
                break
            if key in selected_keys:
                continue
            rec = boards[key]
            selected.append({
                "key": key,
                "slug": rec["slug"],
                "company": rec["company"],
                "pool": "priority",
                "ring_index": None,
                "record": rec,
            })
            selected_keys.add(key)

        return selected

    def commit_attempt(
        self,
        provider: str,
        slug: str,
        http_status: int,
        job_count: int = 0,
        match_count: int = 0,
        eligible_count: int = 0,
        now: Optional[datetime] = None,
        rekey_slug: Optional[str] = None,
    ) -> None:
        """Records the outcome of a live board fetch and updates health/backoff timestamps."""
        prov = provider.strip().casefold()
        boards = self._provider_state(prov)["boards"]
        key = slug_key(slug)
        rec = boards.get(key)
        if rec is None:
            return

        # Support Lever US -> EU one-time re-keying
        if rekey_slug and slug_key(rekey_slug) != key:
            valid_new = validate_slug(prov, rekey_slug)
            if valid_new:
                new_key = slug_key(valid_new)
                rec["slug"] = valid_new
                boards.pop(key, None)
                boards[new_key] = rec
                key = new_key

        now_dt = _utc_now(now)
        rec["last_checked_at"] = _iso(now_dt)
        rec["last_http_status"] = int(http_status)

        if http_status == 200:
            rec["consecutive_failures"] = 0
            rec["job_count"] = int(job_count)
            rec["match_count"] = int(match_count)
            rec["eligible_count"] = int(eligible_count)
            if int(eligible_count) > 0:
                rec["consecutive_zero_eligible"] = 0
            else:
                rec["consecutive_zero_eligible"] = int(rec.get("consecutive_zero_eligible", 0) or 0) + 1

            rec["status"] = "active" if job_count > 0 else "empty"
            if int(rec["consecutive_zero_eligible"]) >= 3:
                # 21-day geo-yield backoff for boards returning 0 eligible across 3 consecutive scans
                rec["next_due_at"] = _iso(now_dt + timedelta(days=21))
            elif job_count > 0:
                cooldown = timedelta(hours=24) if self._is_priority(rec) else timedelta(days=7)
                rec["next_due_at"] = _iso(now_dt + cooldown)
            else:
                rec["next_due_at"] = _iso(now_dt + timedelta(days=7))
        elif http_status in (404, 410):
            failures = int(rec.get("consecutive_failures", 0) or 0) + 1
            rec["consecutive_failures"] = failures
            rec["job_count"] = 0
            rec["match_count"] = 0
            rec["eligible_count"] = 0
            if failures == 1:
                rec["status"] = "failed"
                rec["next_due_at"] = _iso(now_dt + timedelta(days=7))
            elif failures == 2:
                rec["status"] = "failed"
                rec["next_due_at"] = _iso(now_dt + timedelta(days=30))
            else:
                rec["status"] = "archived"
                rec["next_due_at"] = ""
        elif http_status == 429:
            # Rate limited: do NOT increment permanent failure count
            rec["next_due_at"] = _iso(now_dt + timedelta(hours=24))
        else:
            # Transient 5xx, timeout (0), or network error
            failures = int(rec.get("consecutive_failures", 0) or 0) + 1
            rec["consecutive_failures"] = failures
            if failures >= 5:
                rec["status"] = "archived"
                rec["next_due_at"] = ""
            else:
                rec["status"] = "failed"
                rec["next_due_at"] = _iso(now_dt + timedelta(days=1))

    def advance_rotation(
        self,
        provider: str,
        attempted_items: Sequence[Dict[str, Any]],
        mode: str = "sequential",
        seed: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> None:
        """
        Atomically advances sequential cursor or random cycle tracking ONLY for
        exploration boards that were actually attempted in the run.
        """
        if not attempted_items:
            return
        prov = provider.strip().casefold()
        pstate = self._provider_state(prov)
        boards = pstate["boards"]
        if not boards:
            return
        rot = pstate["rotation"]
        normalized_mode = (mode or "sequential").strip().casefold()

        exploration_attempts = [item for item in attempted_items if item.get("pool") == "exploration"]
        if not exploration_attempts:
            return

        if normalized_mode == "sequential":
            ring_len = len(boards)
            ring_indices = [item["ring_index"] for item in exploration_attempts if item.get("ring_index") is not None]
            if ring_indices and ring_len > 0:
                rot["sequential_cursor"] = (ring_indices[-1] + 1) % ring_len
                if any(
                    ring_indices[i] < ring_indices[i - 1]
                    for i in range(1, len(ring_indices))
                ) or rot["sequential_cursor"] == 0:
                    rot["cycle_number"] = int(rot.get("cycle_number", 1) or 1) + 1
        else:
            visited = set(rot.get("random_visited_slugs", []))
            wrapped = any(item.get("wrapped_cycle") for item in exploration_attempts)
            if wrapped:
                max_cycle = max(int(item.get("cycle_number", 1) or 1) for item in exploration_attempts)
                rot["cycle_number"] = max_cycle
                rot["random_cycle_seed"] = str(seed or _utc_now(now).date().isoformat())
                visited = {
                    slug_key(item.get("final_slug") or item["slug"])
                    for item in exploration_attempts
                    if int(item.get("cycle_number", 1) or 1) == max_cycle
                }
            else:
                if not rot.get("random_cycle_seed"):
                    rot["random_cycle_seed"] = str(seed or _utc_now(now).date().isoformat())
                for item in exploration_attempts:
                    visited.add(slug_key(item.get("final_slug") or item["slug"]))

            # If all non-archived non-priority boards have been visited, start next cycle cleanly
            non_archived_keys = {k for k, r in boards.items() if r.get("status") != "archived" and not self._is_priority(r)}
            if non_archived_keys and non_archived_keys.issubset(visited):
                rot["cycle_number"] = int(rot.get("cycle_number", 1) or 1) + 1
                rot["random_cycle_seed"] = str(seed or _utc_now(now).date().isoformat())
                visited = set()

            rot["random_visited_slugs"] = sorted(visited)

    def provider_summary(self, provider: str) -> Dict[str, Any]:
        prov = provider.strip().casefold()
        pstate = self._provider_state(prov)
        boards = pstate["boards"]
        counts = {"total": len(boards), "unverified": 0, "active": 0, "empty": 0, "failed": 0, "archived": 0, "priority": 0}
        for rec in boards.values():
            st = rec.get("status", "unverified")
            if st in counts:
                counts[st] += 1
            if self._is_priority(rec) and st != "archived":
                counts["priority"] += 1
        rot = pstate["rotation"]
        counts["sequential_cursor"] = int(rot.get("sequential_cursor", 0) or 0)
        counts["cycle_number"] = int(rot.get("cycle_number", 1) or 1)
        counts["random_visited"] = len(rot.get("random_visited_slugs", []))
        return counts
