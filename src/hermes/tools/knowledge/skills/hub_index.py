"""Explicit Hub searches. The published index names packages, it cannot grant trust.
The active profile's cache is shared with the CLI and usable when a refresh fails.
"""

import hashlib
import io
import json
import time
import zipfile
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, atomic_write, write_json
from hermes.tools.knowledge.skills import hub_registries
from hermes.tools.knowledge.skills.hub_sources import (
    Offer,
    catalog,
    contained,
    github_offer,
    optional_skills_dir,
    relative_path,
    well_known_entries,
    well_known_index,
    well_known_offer,
)
from hermes.tools.knowledge.skills.manifest import Manifest, parse_manifest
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


def _read(cache: Path, fetch: Callable[[], bytes]) -> tuple[list[Any], bool]:
    cached = None
    with suppress(OSError, ValueError):
        cached = _rows(cache.read_bytes())
        if time.time() - cache.stat().st_mtime <= _TTL:
            return cached, False
    try:
        data = fetch()
        rows = _rows(data)
    except (Blocked, HttpError, TooLarge, ValueError, OSError, zipfile.BadZipFile, RuntimeError) as error:
        if cached is not None:
            return cached, True
        raise ValueError(f"Could not read the Skills Hub index: {error}") from None
    with suppress(OSError):
        cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(cache, data)
    return rows, False


def taps(local: Path) -> list[dict[str, str]]:
    try:
        data = json.loads(contained(local, ".hub/taps.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    found = data.get("taps") if isinstance(data, dict) else None
    if not isinstance(found, list) or not all(isinstance(t, dict) and isinstance(t.get("repo"), str) for t in found):
        raise ValueError("Unrecognized skills/.hub/taps.json format.")
    return found


def _tap(repo: str, path: str) -> str:
    if github_offer("github/" + repo).path:
        raise ValueError("Enter a GitHub repository as owner/repo.")
    return relative_path(path) + "/" if path else ""


def change_tap(local: Path, repo: str, *, path: str = "skills/", remove: bool = False) -> bool:
    prefix = _tap(repo, path)
    target = contained(local, ".hub/taps.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    with FileLock.beside(target):
        current = taps(local)
        kept = [t for t in current if t["repo"].casefold() != repo.casefold()]
        if remove == (len(kept) == len(current)):
            return False
        if not remove:
            kept.append({"repo": repo, "path": prefix})
        write_json(target, {"taps": kept})
        return True


def _tap_index(repo: str, prefix: str, http: Http, endpoints: Endpoints) -> bytes:
    archive = http.get(endpoints.url(f"https://codeload.github.com/{repo}/zip/HEAD"), timeout=15).body
    rows = []
    size = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        for item in package.infolist():
            path = item.filename.partition("/")[2]
            if not path.startswith(prefix) or path.rpartition("/")[2] != "SKILL.md":
                continue
            folder = path.rpartition("/")[0]
            if folder and relative_path(folder) != folder:
                continue
            size += item.file_size
            if size > 64 * 1024 * 1024:
                raise ValueError("Tap exceeds 64 MiB of skill descriptions.")
            entry = parse_manifest(package.read(item), lenient=True)
            if isinstance(entry, Manifest):
                identifier = f"{repo}/{folder}" if folder else repo
                rows.append({"source": "github", "name": entry.name or identifier.rsplit("/", 1)[-1],
                             "description": entry.description, "identifier": identifier})
    return json.dumps({"skills": rows}).encode()


def _read_tap(local: Path, tap: Mapping[str, str], http: Http, endpoints: Endpoints) -> tuple[list[Any], bool]:
    repo = tap["repo"]
    prefix = _tap(repo, tap.get("path", "skills/"))
    digest = hashlib.sha256(f"{repo}/{prefix}".encode()).hexdigest()
    cache = contained(local, f".hub/index-cache/tap-{digest}.json")
    return _read(cache, lambda: _tap_index(repo, prefix, http, endpoints))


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
        if raw in hub_registries.REGISTRIES:
            # A registry skill installs from its registry under the identifier the index gives it.
            if name and hub_registries.registry_of(identifier) == raw:
                yield Offer(identifier, name, description, "", source=raw)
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
    if source in ("all", "well-known") and (index := well_known_index(query)) is not None:
        http = Http(environ, policy=policy or UrlPolicy())
        try:
            rows = well_known_entries(index, http)
        except (Blocked, HttpError, TooLarge) as error:
            raise ValueError(f"Unable to read {index}: {error}") from None
        base = index.removesuffix("/index.json")
        for row in rows:
            if isinstance(row.get("name"), str) and row["name"]:
                offer = well_known_offer(base, row)
                matches[offer.identifier] = offer
        return Results(tuple(matches.values()), False)
    if source != "official":
        http = Http(environ, policy=policy or UrlPolicy())
        issues = []
        try:
            cache = contained(local, ".hub/index-cache/hermes-index.json")
            rows, stale = _read(cache, lambda: http.get(endpoints.url(_URL), timeout=15).body)
        except ValueError as error:
            issues.append(str(error))
        else:
            for entry in _remote(rows, source, text):
                matches.setdefault(entry.identifier, entry)
        if source in ("all", "github"):
            for tap in taps(local):
                try:
                    rows, old = _read_tap(local, tap, http, endpoints)
                except ValueError as error:
                    issues.append(str(error))
                    continue
                stale |= old
                for entry in _remote(rows, source, text):
                    matches.setdefault(entry.identifier, entry)
        if issues and not matches:
            raise ValueError("; ".join(issues))
        stale |= bool(issues)

    def rank(row: Offer) -> int:
        name = row.name.casefold()
        return (name == text, name.startswith(text), text in name.split(), text in name, True).index(True)

    found = list(matches.values())
    if text:
        found.sort(key=rank)
    return Results(tuple(found), stale)
