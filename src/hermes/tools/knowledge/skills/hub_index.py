"""Explicit Hub searches. The published index names packages, it cannot grant trust.
The active profile's cache is shared with the CLI and usable when a refresh fails.
"""

import hashlib
import io
import json
import re
import time
import zipfile
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, atomic_write, write_json
from hermes.core.units import Seconds, seconds
from hermes.tools.knowledge.skills import hub_registries, hub_search, hub_sources
from hermes.tools.knowledge.skills.hub_sources import (
    TRUSTED_REPOS,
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


# `main`'s tools/skills_hub_models.py TRUST_RANK, and the most each source gives one search (`unified_search` asks
# every source for 50).
TRUST_RANK = {"builtin": 2, "trusted": 1, "community": 0}
SOURCE_IDS = frozenset({"all", "official", "hermes-index", "skills-sh", "well-known", "url", "github", "clawhub",
                        "lobehub", "browse-sh"})
_EACH = 50
# How many rows each source gives one search: `main`'s unified_search asks every source for 50; its CLI browse
# (an empty query) passes _BROWSE_LIMITS, its desktop/TUI browse _BROWSE_API_LIMITS.
SEARCH: Mapping[str, int] = {"hermes-index": _EACH}   # every other source: _EACH too
BROWSE: Mapping[str, int] = {"hermes-index": 1_000_000, "official": 200, "skills-sh": 200, "well-known": 50,
                             "github": 200, "clawhub": 500, "lobehub": 500, "browse-sh": 500}
BROWSE_API: Mapping[str, int] = {"hermes-index": 5000, "official": 100, "skills-sh": 100, "well-known": 25,
                                 "github": 100, "clawhub": 50, "lobehub": 50, "browse-sh": 500}
_BROWSE_SH = "https://browse.sh/api/skills"
_REGISTRY_TTL = 3600   # `main`'s INDEX_CACHE_TTL for a registry's catalog in the shared index cache


def _matches(text: str, *fields: object) -> bool:
    """`main`'s _matches_query: a substring of the fields joined (a list joined by spaces), case-insensitive."""
    return text in " ".join(" ".join(map(str, f)) if isinstance(f, list | tuple) else str(f) for f in fields).lower()


def _official(optional: Path, text: str, most: int = _EACH) -> list[Offer]:
    """`main`'s OptionalSkillSource.search over this install's optional skills: name, description (its first 200
    characters, as listed) and tags."""
    found = []
    for offer in catalog(optional):
        offer = replace(offer, description=offer.description[:200])
        if _matches(text, offer.name, offer.description, offer.tags):
            found.append(offer)
        if len(found) >= most:
            break
    return found


def _provider(row: Mapping[str, object]) -> str:
    extra = row.get("extra")
    return str(extra.get("provider") or "").strip().lower() if isinstance(extra, dict) else ""


def _trust(row: Mapping[str, object], official: frozenset[str]) -> str:
    """What this build trusts an index row as. The index names packages; it cannot grant trust: an official skill
    this install ships is builtin, a skill from a repository on the trusted list (`main`'s skills_guard
    TRUSTED_REPOS) is trusted, the rest community. The index `main` reads states the same for the same rows."""
    identifier, repo = str(row.get("identifier", "")), str(row.get("repo") or "").lower()
    if row.get("source") == "official":
        return "builtin" if identifier in official else "community"
    if row.get("source") in ("github", "skills.sh", "skills-sh") and repo in TRUSTED_REPOS:
        return "trusted"
    return "community"


def _indexed(rows: Iterable[Any], text: str, official: frozenset[str], most: int = _EACH) -> list[Offer]:
    """`main`'s HermesIndexSource.search: the rows naming *text* in their name, description, tags, identifier or
    provider, exact name first, then name prefix, provider, a whole word, a name substring, the rest (index order
    within each); under the identifier and source the index gives them (`hermes skills install` takes each)."""
    scored: list[tuple[int, int, Offer]] = []
    for i, row in enumerate(r for r in rows if isinstance(r, dict) and r.get("identifier")):
        name, provider = str(row.get("name", "")).lower(), _provider(row)
        tags = tuple(map(str, row["tags"])) if isinstance(row.get("tags"), list) else ()
        if text and not _matches(text, name, str(row.get("description", "")).lower(), tags,
                                 str(row.get("identifier", "")).lower(), provider):
            continue
        ranks = (name == text, name.startswith(text), provider == text,
                 text in name.split() or text in provider.split(), text in name, True)
        offer = Offer(str(row.get("identifier", "")), str(row.get("name", "")), str(row.get("description", "")), "",
                      str(row.get("repo") or ""), str(row.get("path") or ""),
                      source=str(row.get("source") or "hermes-index"), tags=tags,
                      rated=_trust(row, official))
        scored.append((ranks.index(True) if text else 0, i, offer))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [offer for _, _, offer in scored[:most]]


def _memo(cache: Path, fetch: Callable[[], bytes]) -> Any:
    """A registry's catalog in the shared index cache for an hour (`main`'s _memo_json); None when it cannot be read
    and nothing fresh is cached."""
    with suppress(OSError, ValueError):
        if time.time() - cache.stat().st_mtime <= _REGISTRY_TTL:
            return json.loads(cache.read_bytes())
    try:
        data = fetch()
        value = json.loads(data)
    except (Blocked, HttpError, TooLarge, ValueError, OSError):
        return None
    with suppress(OSError):
        cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(cache, data)
    return value


def _browse_sh(local: Path, text: str, http: Http, endpoints: Endpoints, most: int = _EACH) -> list[Offer]:
    """`main`'s BrowseShSource.search: browse.sh's live catalog, matched on name, title, description, hostname,
    category and tags, in catalog order."""
    data = _memo(contained(local, ".hub/index-cache/browse_sh_catalog.json"),
                 lambda: http.get(endpoints.url(_BROWSE_SH), timeout=20).body)
    items = data.get("skills") if isinstance(data, dict) else None
    found: list[Offer] = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict):
            continue
        slug, name = str(item.get("slug") or ""), str(item.get("name") or "")
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        if not _matches(text, name, item.get("title", ""), item.get("description", ""), item.get("hostname", ""),
                        item.get("category", ""), tags) or not slug or not name:
            continue
        description = str(item.get("description", item.get("title", name)))
        if len(description) > 1024:
            description = description[:1021] + "..."
        found.append(Offer(f"browse-sh/{slug}", name, description, "", source="browse-sh", rated="community",
                           tags=tuple(map(str, tags))))
        if len(found) >= most:
            break
    return found


def merged(found: Iterable[Offer], limit: int | None) -> tuple[Offer, ...]:
    """`main`'s unified_search merge: one row per identifier (the higher trust kept, the first on a tie), stably
    sorted by trust, cut to *limit*."""
    kept: dict[str, Offer] = {}
    for offer in found:
        seen = kept.get(offer.identifier)
        if seen is None or TRUST_RANK.get(offer.trust, 0) > TRUST_RANK.get(seen.trust, 0):
            kept[offer.identifier] = offer
    rows = sorted(kept.values(), key=lambda o: -TRUST_RANK.get(o.trust, 0))
    return tuple(rows if limit is None else rows[:max(limit, 0)])


_LIVE = ("skills-sh", "clawhub", "lobehub")   # `main`'s _INDEX_MISS_FALLBACK_IDS less well-known (URLs only)
_OVERALL = seconds(30)    # `main`'s overall_timeout
FALLBACK = seconds(8)     # `main`'s _INDEX_MISS_FALLBACK_BUDGET


def _live(ids: Iterable[str], local: Path, text: str, http: Http, endpoints: Endpoints,
          budget: hub_search.Budget, each: Mapping[str, int] = SEARCH) -> list[Offer]:
    """The registries in *ids* searched at once; each stops when *budget* runs out, so this returns by then."""
    cache = contained(local, ".hub/index-cache")
    def most(name: str) -> int:
        return each.get(name, _EACH)

    asks: dict[str, Callable[[], list[Offer]]] = {
        "skills-sh": lambda: hub_search.skills_sh(text, most("skills-sh"), http, endpoints, budget),
        "clawhub": lambda: hub_search.clawhub(text, most("clawhub"), http, endpoints, budget,
                                              cache / "clawhub_catalog_v1.json"),
        "lobehub": lambda: hub_search.lobehub(text, most("lobehub"), http, endpoints, budget,
                                              cache / "lobehub_index.json"),
    }
    chosen = [asks[i] for i in ids]
    with ThreadPoolExecutor(max_workers=len(chosen), thread_name_prefix="skills-search") as pool:
        return [row for rows in pool.map(lambda ask: ask(), chosen) for row in rows]


def search(local: Path, environ: Mapping[str, str], query: str, *, source: str = "all", limit: int | None = None,
           policy: UrlPolicy | None = None, endpoints: Endpoints = DIRECT, fallback: Seconds = FALLBACK,
           each: Mapping[str, int] = SEARCH) -> Results:
    """The Skills Hub's search (`main`'s unified_search). With the Skills index answering: the optional skills, the
    index and browse.sh's live catalog; the registries the index covers are asked only when it has nothing for a
    query (within *fallback* seconds). Without it: those registries, browse.sh and the taps. *limit* None keeps
    every row (a caller pages them). *each*: how many rows a source gives (`SEARCH`: 50 each; `BROWSE`: main's browse
    limits, the index whole)."""
    text = query.lower()
    optional = optional_skills_dir(environ)
    if source in ("all", "well-known") and (index := well_known_index(query)) is not None:
        http = Http(environ, policy=policy or UrlPolicy())
        try:
            rows = well_known_entries(index, http)
        except (Blocked, HttpError, TooLarge) as error:
            raise ValueError(f"Unable to read {index}: {error}") from None
        base = index.removesuffix("/index.json")
        found = [o for o in _official(optional, text) if source == "all"]
        found += [well_known_offer(base, row) for row in rows if isinstance(row.get("name"), str) and row["name"]]
        return Results(merged(found, limit), False)
    # `main` asks the optional skills alongside any source id; a provider (`--source nvidia`) narrows to that
    # provider's rows, which the optional skills never carry.
    found = _official(optional, text, each.get("official", _EACH)) if source in SOURCE_IDS else []
    shipped = frozenset(o.identifier for o in catalog(optional))
    stale = False
    if source != "official":
        http = Http(environ, policy=policy or UrlPolicy())
        issues = []
        index_rows: list[Any] = []
        try:
            cache = contained(local, ".hub/index-cache/hermes-index.json")
            index_rows, stale = _read(cache, lambda: http.get(endpoints.url(_URL), timeout=15).body)
        except ValueError as error:
            issues.append(str(error))
        if source == "all":
            indexed = _indexed(index_rows, text, shipped, each.get("hermes-index", _EACH))
            found += indexed
        elif source not in SOURCE_IDS:
            # A provider (`--source openai`): the index narrowed to its rows before they are ranked and cut, as
            # `main` does (e75b5a2d38); no registry is asked for it (5457c48df2).
            mine = [r for r in index_rows if isinstance(r, dict) and _provider(r) == source.strip().lower()]
            found += _indexed(mine, text, shipped, each.get("hermes-index", _EACH))
        elif source not in _LIVE:
            found += _remote(index_rows, source, text.strip())
        if source in ("all", "browse-sh"):
            found += _browse_sh(local, text, http, endpoints, each.get("browse-sh", _EACH))
        # The registries' own search: one a --source names; all of them when there is no index; or, within a
        # short budget, when the index (which lags them) has nothing for the words asked.
        if source in _LIVE:
            found += _live((source,), local, text, http, endpoints, hub_search.Budget(_OVERALL), each)
        elif source == "all" and not index_rows:
            found += _live(_LIVE, local, text, http, endpoints, hub_search.Budget(_OVERALL), each)
        elif source == "all" and text.strip() and not indexed:
            found += _live(_LIVE, local, text, http, endpoints, hub_search.Budget(fallback), each)
        if source == "github" or (source == "all" and not index_rows):
            for tap in taps(local):
                try:
                    rows, old = _read_tap(local, tap, http, endpoints)
                except ValueError as error:
                    issues.append(str(error))
                    continue
                stale |= old
                found += _remote(rows, "github", text.strip())
        if issues and not found:
            raise ValueError("; ".join(issues))
        stale |= bool(issues)
    return Results(merged(found, limit), stale)


def _key(text: str) -> str:
    """`main`'s _slug_key: separator-insensitive ("Blender Bpy Enhanced" == "blender-bpy-enhanced")."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def named(local: Path, environ: Mapping[str, str], name: str, *, policy: UrlPolicy | None = None,
          endpoints: Endpoints = DIRECT) -> Offer:
    """The one skill a short name (no `/`) means, as `main`'s _resolve_short_name finds it: the first 20 search
    results whose name is *name*, else whose name or identifier's last segment is it ignoring separators; one wins,
    or the single official one among several. ValueError, in `main`'s words, otherwise."""
    want = name.strip().lower()
    # An optional skill this install ships under exactly that name is what `main`'s search picks whatever else it
    # finds (its official row wins among exact hits): no need to ask the network.
    shipped = [o for o in catalog(optional_skills_dir(environ)) if o.name.strip().lower() == want]
    if len(shipped) == 1:
        return shipped[0]
    rows = search(local, environ, name, limit=20, policy=policy, endpoints=endpoints).rows
    hits = [r for r in rows if r.name.strip().lower() == want]
    if not hits and (key := _key(want)):
        hits = [r for r in rows if key in (_key(r.name), _key(r.identifier.split("/")[-1]))]
    official = [r for r in hits if r.source == "official"]
    if len(hits) == 1 or len(official) == 1:
        return hits[0] if len(hits) == 1 else official[0]
    if hits:
        raise ValueError(f"Multiple skills named '{name}' found: " + ", ".join(r.identifier for r in hits)
                         + ". Use the full identifier to install a specific one.")
    if rows:
        raise ValueError(f"No exact match for '{name}'. Did you mean one of these? "
                         + ", ".join(f"{r.name} ({r.identifier})" for r in rows[:5]))
    raise ValueError(f"No skill named '{name}' found in any source.")


def fetchable(offer: Offer) -> str:
    """The identifier `hub_sources.fetch` takes for a search row: a ClawHub row's bare slug names its registry."""
    if offer.source == "clawhub" and "/" not in offer.identifier and not offer.identifier.startswith("@"):
        return f"clawhub/{offer.identifier}"
    return offer.identifier


def target(local: Path, environ: Mapping[str, str], identifier: str, *, policy: UrlPolicy | None = None,
           endpoints: Endpoints = DIRECT) -> str:
    """What `hermes skills install|inspect <identifier>` fetches: a full identifier as given; a short name (no `/`,
    no `@owner`) resolved through the search first, as `main` does (`_full_identifier`)."""
    if "/" in identifier or identifier.startswith("@") or not identifier.strip():
        return identifier
    return fetchable(named(local, environ, identifier, policy=policy, endpoints=endpoints))


def same_skill(identifier: str, source: str = "") -> str:
    """One key for every spelling of a hub skill's identifier, so a search row and the lock row of its install match
    (`main` f73b3147f3, 82d7e2dba7): a ClawHub skill by its slug (`slug`, `clawhub/slug`, `@owner/slug` all
    `clawhub/slug`, only for a ClawHub row or a ClawHub spelling); a GitHub or skills.sh path with its prefix
    (`owner/repo/path` is `github/owner/repo/path`); anything else as written."""
    text = identifier.strip()
    claw = source == "clawhub" or text.startswith(("clawhub/", "@"))
    if claw and (parsed := hub_registries.clawhub_id(text)) is not None:
        return f"clawhub/{parsed[0].lower()}"
    if "/" in text and not text.startswith(("official/", "lobehub/", "browse-sh/", "well-known:", "http://",
                                            "https://", "clawhub/", "@")):
        with suppress(ValueError):
            return github_offer(text).identifier
    return text


_INDEX_ID_PREFIXES = ("skills-sh/", "skills.sh/", "official/", "github/", "clawhub/")


def _bare(identifier: str) -> str:
    return next((identifier[len(p):] for p in _INDEX_ID_PREFIXES if identifier.startswith(p)), identifier)


def _entry(rows: Iterable[Any], identifier: str) -> Mapping[str, Any] | None:
    """`main`'s HermesIndexSource._find_entry: the row with exactly this identifier, else the first whose identifier
    is the same once a source prefix is taken off both."""
    listed = [r for r in rows if isinstance(r, dict) and isinstance(r.get("identifier"), str)]
    return (next((r for r in listed if r["identifier"] == identifier), None)
            or next((r for r in listed if _bare(r["identifier"]) == _bare(identifier)), None))


def _from_index(row: Mapping[str, Any], identifier: str, name: str, repos: hub_sources.Repositories
                ) -> hub_sources.Package | None:
    """`main`'s HermesIndexSource.fetch: the folder the index resolved, then its `repo/path`; for a skills.sh row
    whose folder is not there, the skill found in its repository (a concrete GitHub path that is gone stays gone:
    never whatever skill remains there). Installed under the folder's name (a root skill: the repository's), a
    skills.sh skill in a generic `skills/` folder under its slug; recorded under *identifier* and the row's source."""
    repo, path = str(row.get("repo") or ""), str(row.get("path") or "")
    slug = path.rstrip("/").rsplit("/", 1)[-1]
    skills_sh = row.get("source") in ("skills.sh", "skills-sh")
    found = None
    for github_id in (row.get("resolved_github_id"), f"{repo}/{path}" if repo and path else None):
        if isinstance(github_id, str) and github_id:
            with suppress(ValueError):
                found = repos.folder(github_id)
            if found is not None:
                break
    if found is None and skills_sh and repo and slug and (at := repos.find(repo, slug)) is not None:
        found = repos.folder(at)
    if found is None:
        return None
    upstream, folder, files = found
    named = folder.rsplit("/", 1)[-1] or upstream.rsplit("/", 1)[-1]
    if skills_sh and named == "skills":
        named = slug
    offer = Offer(identifier, named, str(row.get("description") or ""), "", upstream, folder,
                  source=str(row.get("source") or "hermes-index"))
    return hub_sources.package(offer, files, name or named)


def fetch(local: Path, environ: Mapping[str, str], identifier: str, *, name: str = "",
          policy: UrlPolicy | None = None, endpoints: Endpoints = DIRECT) -> hub_sources.Package:
    """What `hermes skills install|inspect <identifier>` fetches, in `main`'s source order: a short name resolved
    through the search first; this install's optional skill; the folder the Skills index names for an identifier it
    lists (76019320fb: never a same-named folder found by looking); otherwise the source the identifier names."""
    identifier = target(local, environ, identifier, policy=policy, endpoints=endpoints)
    optional = optional_skills_dir(environ)
    plain = (not identifier.startswith(("official/", "https://", "http://"))
             and hub_sources.well_known(identifier) is None and hub_registries.registry_of(identifier) is None)
    if plain:
        http = Http(environ, policy=policy or UrlPolicy())
        try:
            rows, _ = _read(contained(local, ".hub/index-cache/hermes-index.json"),
                            lambda: http.get(endpoints.url(_URL), timeout=15).body)
        except ValueError:
            rows = []
        row = _entry(rows, identifier)
        if row is not None and row.get("source") in ("github", "skills.sh", "skills-sh"):
            try:
                found = _from_index(row, identifier, name, hub_sources.Repositories(http, endpoints))
            except (Blocked, HttpError, TooLarge, zipfile.BadZipFile) as error:
                raise ValueError(f"Unable to fetch skill: {error}") from None
            if found is not None:
                return found
    return hub_sources.fetch(optional, identifier, environ, name=name, policy=policy, endpoints=endpoints)
