"""Explicit Hub searches. The published index names packages, it cannot grant trust.
The active profile's cache is shared with the CLI and usable when a refresh fails.
"""

import json
import time
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import atomic_write
from hermes.tools.knowledge.skills.hub_sources import Offer, catalog, contained, github_offer, optional_skills_dir
from hermes.tools.net import DIRECT, Blocked, Endpoints, Http, HttpError, TooLarge, UrlPolicy

_URL = "https://hermes-agent.nousresearch.com/docs/api/skills-index.json"
_TTL = 6 * 3600


@dataclass(frozen=True, slots=True)
class Results:
    rows: tuple[Offer, ...]
    stale: bool = False


def _rows(data: bytes) -> list[Any]:
    value = json.loads(data)
    if not isinstance(value, dict) or not isinstance(value.get("skills"), list):
        raise ValueError("The Skills Hub index has no skill list.")
    return value["skills"]


def _read(local: Path, http: Http, endpoints: Endpoints) -> tuple[list[Any], bool]:
    cache = contained(local, ".hub/index-cache/hermes-index.json")
    cached = None
    with suppress(OSError, ValueError):
        cached = _rows(cache.read_bytes())
        if time.time() - cache.stat().st_mtime <= _TTL:
            return cached, False
    try:
        data = http.get(endpoints.url(_URL), headers={"Accept-Encoding": "identity"}, timeout=15).body
        rows = _rows(data)
    except (Blocked, HttpError, TooLarge, ValueError, OSError) as error:
        if cached is not None:
            return cached, True
        raise ValueError(f"Could not read the Skills Hub index: {error}") from None
    with suppress(OSError):
        cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(cache, data)
    return rows, False


def _remote(rows: Iterable[Any], source: str, query: str) -> Iterable[Offer]:
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = str(row.get("source") or "").casefold().replace("skills.sh", "skills-sh")
        extra = row.get("extra")
        provider = str(extra.get("provider", "")).casefold() if isinstance(extra, dict) else ""
        if source != "all" and source not in (raw, provider):
            continue
        name = str(row.get("name") or "")
        description = str(row.get("description") or "")
        identifier = str(row.get("identifier") or "")
        if query not in f"{name} {description} {identifier} {provider} {row.get('tags', '')}".casefold():
            continue
        # Fetch the concrete directory in the index. Do not substitute a different package
        # from the same repository if the indexed path moved or disappeared.
        target = row.get("resolved_github_id")
        if not target and row.get("repo") and row.get("path"):
            target = f"{row['repo']}/{row['path']}"
        if not target and raw in ("github", "skills-sh"):
            target = identifier.removeprefix("skills-sh/").removeprefix("skills.sh/")
        if not name or not isinstance(target, str) or not target:
            continue
        target = target.removeprefix("github/")
        kind = "skills-sh" if raw == "skills-sh" and not row.get("resolved_github_id") else "github"
        try:
            yield github_offer(f"{kind}/{target}", name, description)
        except ValueError:
            continue


def search(local: Path, environ: Mapping[str, str], query: str, *, source: str = "all",
           policy: UrlPolicy | None = None, endpoints: Endpoints = DIRECT) -> Results:
    text = query.strip().casefold()
    matches: dict[str, Offer] = {}
    stale = False
    if source in ("all", "official"):
        for offer in catalog(optional_skills_dir(environ)):
            if text in f"{offer.identifier} {offer.name} {offer.description}".casefold():
                matches[offer.identifier] = offer
    if source != "official":
        try:
            rows, stale = _read(local, Http(environ, policy=policy or UrlPolicy()), endpoints)
        except ValueError:
            if not matches:
                raise
            stale = True
        else:
            for entry in _remote(rows, source, text):
                matches.setdefault(entry.identifier, entry)

    def rank(row: Offer) -> int:
        name = row.name.casefold()
        return (name == text, name.startswith(text), text in name.split(), text in name, True).index(True)

    found = list(matches.values())
    if text:
        found.sort(key=rank)
    return Results(tuple(found), stale)
