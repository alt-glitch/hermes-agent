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

from hermes.core.fs import FileLock, atomic_write, write_json
from hermes.core.json import JsonObject, JsonValue
from hermes.core.units import Seconds, seconds
from hermes.tools.knowledge.skills import hub_registries, hub_search, hub_sources
from hermes.tools.knowledge.skills.hub_sources import (
    LIVE_DESCRIPTION,
    TRUSTED_REPOS,
    Budget,
    LiveOfficial,
    Offer,
    Repositories,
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


def _rows(data: bytes) -> list[JsonObject]:
    """The skill rows of an index or a tap's listing; an entry that is not an object is no row (`main` skips it)."""
    value = json.loads(data)
    if not isinstance(value, dict) or not isinstance(skills := value.get("skills"), list):
        raise ValueError("The Skills Hub index has no skill list.")
    return [row for row in skills if isinstance(row, dict)]


def _read(cache: Path, fetch: Callable[[], bytes]) -> tuple[list[JsonObject], bool]:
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


# `main`'s GitHubSource.DEFAULT_TAPS: the repositories `--source github` lists (and a search with no Skills index),
# before the user's own taps. `bucket` is the hub category of a tap whose repository ships no grouping of its own.
DEFAULT_TAPS: tuple[Mapping[str, str], ...] = (
    {"repo": "openai/skills", "path": "skills/.curated/"},
    {"repo": "openai/skills", "path": "skills/.system/"},
    {"repo": "anthropics/skills", "path": "skills/"},
    {"repo": "huggingface/skills", "path": "skills/"},
    {"repo": "NVIDIA/skills", "path": "skills/"},
    {"repo": "wandb/skills", "path": "skills/"},
    {"repo": "qdrant/skills", "path": "skills/"},
    {"repo": "pinecone-io/skills", "path": "skills/"},
    {"repo": "makenotion/skills", "path": "skills/"},
    {"repo": "Airtable/skills", "path": "plugins/airtable/skills/"},
    {"repo": "Shopify/Shopify-AI-Toolkit", "path": "skills/"},
    {"repo": "garrytan/gstack", "path": ""},
    {"repo": "K-Dense-AI/scientific-agent-skills", "path": "skills/", "bucket": "science"},
    *({"repo": "synthetic-sciences/openscience", "path": f"backend/cli/skills/{category}/", "bucket": "science"}
      for category in ("biology", "chemistry", "cloud-compute", "coding", "data-engineering", "databases",
                       "document-parsing", "llm-tools", "ml-inference", "ml-training", "other", "physics", "quantum",
                       "research", "scholar-evaluation", "visualization", "writing")),
)


def _tags(manifest: Manifest) -> list[str]:
    """`main`'s tags of a GitHub skill: `metadata.hermes.tags`, else a top-level `tags` list."""
    tags = manifest.hermes.get("tags") or manifest.frontmatter.get("tags")
    return [str(t) for t in tags] if isinstance(tags, list) else []


def _tap_index(archive: bytes, repo: str, prefix: str) -> bytes:
    """The skills of one tap, as `main`'s _list_skills_in_repo lists them: each folder directly under *prefix* (not
    one whose name starts with `.` or `_`) holding a SKILL.md, named by its front matter or else the folder, with its
    description and tags; identifier `owner/repo/<prefix><folder>`."""
    rows = []
    size = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        for item in package.infolist():
            path = item.filename.partition("/")[2]
            folder, _, leaf = path.removeprefix(prefix).partition("/")
            if (not path.startswith(prefix) or leaf != "SKILL.md" or not folder or folder.startswith((".", "_"))
                    or item.is_dir()):
                continue
            size += item.file_size
            if size > 64 * 1024 * 1024:
                raise ValueError("Tap exceeds 64 MiB of skill descriptions.")
            entry = parse_manifest(package.read(item), lenient=True)
            manifest = entry if isinstance(entry, Manifest) else None
            rows.append({"source": "github", "name": (manifest.name if manifest else "") or folder,
                         "description": manifest.description if manifest else "",
                         "tags": _tags(manifest) if manifest else [], "identifier": f"{repo}/{prefix}{folder}"})
    return json.dumps({"skills": rows}).encode()


def _read_tap(local: Path, tap: Mapping[str, str], repos: Repositories) -> tuple[list[JsonObject], bool]:
    repo = tap["repo"]
    prefix = _tap(repo, tap.get("path", "skills/"))
    digest = hashlib.sha256(f"v2/{repo}/{prefix}".encode()).hexdigest()
    cache = contained(local, f".hub/index-cache/tap-{digest}.json")
    return _read(cache, lambda: _tap_index(repos.archive(repo), repo, prefix))


def _tapped(local: Path, text: str, repos: Repositories, most: int) -> tuple[list[Offer], bool]:
    """`main`'s GitHubSource.search: the skills of every tap (the default ones, then the user's) whose name,
    description or tags hold *text*, one per identifier (the higher trust kept), at most *most*. The taps are read at
    once, a repository several of them share downloaded once, none after *repos*' budget runs out; a tap that cannot
    be read is passed over, as `main` does."""
    every = (*DEFAULT_TAPS, *taps(local))

    def read(tap: Mapping[str, str]) -> tuple[list[JsonObject], bool] | None:
        try:
            return _read_tap(local, tap, repos)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="skills-taps") as pool:
        read_taps = list(pool.map(read, every))
    found: dict[str, Offer] = {}
    stale = False
    for answer in read_taps:
        if answer is None:
            continue
        rows, old = answer
        stale |= old
        for row in rows:
            if not isinstance(identifier := row.get("identifier"), str):
                continue
            tags = tuple(map(str, listed)) if isinstance(listed := row.get("tags"), list) else ()
            name, description = str(row.get("name") or ""), str(row.get("description") or "")
            if not _matches(text, name, description, tags):
                continue
            repo = "/".join(identifier.split("/")[:2])
            offer = Offer(identifier, name, description, "", repo, identifier[len(repo) + 1:], source="github",
                          tags=tags)
            seen = found.get(identifier)
            if seen is None or TRUST_RANK.get(offer.trust, 0) > TRUST_RANK.get(seen.trust, 0):
                found[identifier] = offer
    return list(found.values())[:most], stale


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


def _official(optional: Path, text: str, live: Callable[[], list[str]], most: int = _EACH) -> list[Offer]:
    """`main`'s OptionalSkillSource.search over this install's optional skills: name, description (its first 200
    characters, as listed) and tags; then, while there is room, the ones that landed on the official repository's
    live branch since this install was cut (*live*: their `category/skill` folders), matched on that folder."""
    found = []
    shipped = set()
    for offer in catalog(optional):
        shipped.add(offer.identifier.removeprefix("official/"))
        offer = replace(offer, description=offer.description[:200])
        if _matches(text, offer.name, offer.description, offer.tags):
            found.append(offer)
        if len(found) >= most:
            return found
    for folder in live():
        if folder in shipped or (text and text not in folder.lower()):
            continue
        found.append(Offer(f"official/{folder}", folder.rsplit("/", 1)[-1], LIVE_DESCRIPTION,
                           folder.rpartition("/")[0], rated="builtin"))
        if len(found) >= most:
            break
    return found


def _live_dirs(local: Path, http: Http, endpoints: Endpoints) -> Callable[[], list[str]]:
    """The official repository's live optional-skill folders, read when first asked for and kept in the shared index
    cache for an hour (`main`'s official_optional_dirs memo); none when it cannot be read."""
    def read() -> list[str]:
        # `main`'s file: {"category/skill": true, ...}, so either build reads what the other wrote.
        value = _memo(contained(local, ".hub/index-cache/official_optional_dirs.json"),
                      lambda: json.dumps(dict.fromkeys(LiveOfficial(http, endpoints).dirs(), True)).encode())
        return sorted(d for d in value if isinstance(d, str)) if isinstance(value, dict) else []
    return read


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


def _indexed(rows: Iterable[JsonObject], text: str, official: frozenset[str], most: int = _EACH) -> list[Offer]:
    """`main`'s HermesIndexSource.search: the rows naming *text* in their name, description, tags, identifier or
    provider, exact name first, then name prefix, provider, a whole word, a name substring, the rest (index order
    within each); under the identifier and source the index gives them (`hermes skills install` takes each)."""
    scored: list[tuple[int, int, Offer]] = []
    for i, row in enumerate(r for r in rows if r.get("identifier")):
        name, provider = str(row.get("name", "")).lower(), _provider(row)
        tags = tuple(map(str, listed)) if isinstance(listed := row.get("tags"), list) else ()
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


def _memo(cache: Path, fetch: Callable[[], bytes]) -> JsonValue:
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
        raw_tags = item.get("tags")
        tags = raw_tags if isinstance(raw_tags, list) else []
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
          budget: Budget, each: Mapping[str, int] = SEARCH) -> list[Offer]:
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
           each: Mapping[str, int] = SEARCH, overall: Seconds = _OVERALL) -> Results:
    """The Skills Hub's search (`main`'s unified_search). With the Skills index answering: the optional skills, the
    index and browse.sh's live catalog; the registries the index covers are asked only when it has nothing for a
    query (within *fallback* seconds). Without it: those registries, browse.sh and the taps. *limit* None keeps
    every row (a caller pages them). *each*: how many rows a source gives (`SEARCH`: 50 each; `BROWSE`: main's browse
    limits, the index whole). *overall*: the time every source of one search shares (`main`'s 30 s)."""
    text = query.lower()
    optional = optional_skills_dir(environ)
    if source in ("all", "well-known") and (index := well_known_index(query)) is not None:
        http = Http(environ, policy=policy or UrlPolicy())
        try:
            rows = well_known_entries(index, http)
        except (Blocked, HttpError, TooLarge) as error:
            raise ValueError(f"Unable to read {index}: {error}") from None
        base = index.removesuffix("/index.json")
        found = [o for o in _official(optional, text, _live_dirs(local, http, endpoints)) if source == "all"]
        found += [well_known_offer(base, row) for row in rows if isinstance(row.get("name"), str) and row["name"]]
        return Results(merged(found, limit), False)
    # `main` asks the optional skills alongside any source id; a provider (`--source nvidia`) narrows to that
    # provider's rows, which the optional skills never carry.
    found = (_official(optional, text, _live_dirs(local, Http(environ, policy=policy or UrlPolicy()), endpoints),
                       each.get("official", _EACH)) if source in SOURCE_IDS else [])
    shipped = frozenset(o.identifier for o in catalog(optional))
    stale = False
    if source != "official":
        http = Http(environ, policy=policy or UrlPolicy())
        issues = []
        index_rows: list[JsonObject] = []
        indexed: list[Offer] = []
        # `main` asks the Skills index for every source id it stands for (all, hermes-index, a provider), never for
        # one registry named by --source.
        if source in ("all", "hermes-index") or source not in SOURCE_IDS:
            try:
                cache = contained(local, ".hub/index-cache/hermes-index.json")
                index_rows, stale = _read(cache, lambda: http.get(endpoints.url(_URL), timeout=15).body)
            except ValueError as error:
                issues.append(str(error))
        if source in ("all", "hermes-index"):
            indexed = _indexed(index_rows, text, shipped, each.get("hermes-index", _EACH))
            found += indexed
        elif source not in SOURCE_IDS:
            # A provider (`--source openai`): the index narrowed to its rows before they are ranked and cut, as
            # `main` does (e75b5a2d38); no registry is asked for it (5457c48df2).
            mine = [r for r in index_rows if isinstance(r, dict) and _provider(r) == source.strip().lower()]
            found += _indexed(mine, text, shipped, each.get("hermes-index", _EACH))
        if source in ("all", "browse-sh"):
            found += _browse_sh(local, text, http, endpoints, each.get("browse-sh", _EACH))
        # The registries' own search: one a --source names; all of them when there is no index; or, within a
        # short budget, when the index (which lags them) has nothing for the words asked.
        # `main` gives every source of one search the same 30 s.
        budget = Budget(overall)
        if source in _LIVE:
            found += _live((source,), local, text, http, endpoints, budget, each)
        elif source == "all" and not index_rows:
            found += _live(_LIVE, local, text, http, endpoints, budget, each)
        elif source in ("all", "hermes-index") and text.strip() and not indexed:
            found += _live(_LIVE, local, text, http, endpoints, Budget(fallback), each)
        # GitHub's taps: named by --source, or standing in for the index when there is none.
        if source == "github" or (source == "all" and not index_rows):
            try:
                tapped, old = _tapped(local, text, Repositories(http, endpoints, budget), each.get("github", _EACH))
            except ValueError as error:   # the user's taps.json cannot be read
                issues.append(str(error))
            else:
                found += tapped
                stale |= old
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


@dataclass(frozen=True, slots=True)
class IndexEntry:
    """What installing an identifier the Skills index lists needs from its row."""

    identifier: str
    source: str
    repo: str
    path: str
    resolved: str      # `resolved_github_id`: the folder the index build found, "" when it found none
    description: str

    @property
    def on_github(self) -> bool:
        return self.source in ("github", "skills.sh", "skills-sh")


def _entry(rows: Iterable[JsonObject], identifier: str) -> IndexEntry | None:
    """`main`'s HermesIndexSource._find_entry: the row with exactly this identifier, else the first whose identifier
    is the same once a source prefix is taken off both."""
    listed = [(named, r) for r in rows if isinstance(named := r.get("identifier"), str)]
    row = (next((r for named, r in listed if named == identifier), None)
           or next((r for named, r in listed if _bare(named) == _bare(identifier)), None))
    if row is None:
        return None
    text = {key: value if isinstance(value := row.get(key), str) else "" for key in
            ("identifier", "source", "repo", "path", "resolved_github_id", "description")}
    return IndexEntry(text["identifier"], text["source"] or "hermes-index", text["repo"], text["path"],
                      text["resolved_github_id"], text["description"])


def _from_index(row: IndexEntry, identifier: str, name: str, repos: hub_sources.Repositories
                ) -> hub_sources.Package | None:
    """`main`'s HermesIndexSource.fetch: the folder the index resolved, then its `repo/path`; for a skills.sh row
    whose folder is not there, the skill found in its repository (a concrete GitHub path that is gone stays gone:
    never whatever skill remains there). Installed under the folder's name (a root skill: the repository's), a
    skills.sh skill in a generic `skills/` folder under its slug; recorded under *identifier* and the row's source."""
    slug = row.path.rstrip("/").rsplit("/", 1)[-1]
    skills_sh = row.source in ("skills.sh", "skills-sh")
    found = None
    for github_id in (row.resolved, f"{row.repo}/{row.path}" if row.repo and row.path else ""):
        if github_id:
            with suppress(ValueError):
                found = repos.folder(github_id)
            if found is not None:
                break
    if found is None and skills_sh and row.repo and slug and (at := repos.find(row.repo, slug)) is not None:
        found = repos.folder(at)
    if found is None:
        return None
    upstream, folder, files = found
    named = folder.rsplit("/", 1)[-1] or upstream.rsplit("/", 1)[-1]
    if skills_sh and named == "skills":
        named = slug
    offer = Offer(identifier, named, row.description, "", upstream, folder, source=row.source)
    return hub_sources.package(offer, files, name or named)


def _official_named(local: Path, environ: Mapping[str, str], identifier: str, policy: UrlPolicy | None,
                    endpoints: Endpoints) -> str | None:
    """`main` asks the official optional skills before any other source, by the identifier's last segment: a folder
    of that name in this install, else the one folder of that name on the official repository's live branch. Their
    identifier when one answers, so `skills-sh/x/y/pdf` installs the official `pdf` as `main` does."""
    if identifier.startswith(("official/", "https://", "http://")) or "/" not in identifier.strip("/"):
        return None
    tail = identifier.rstrip("/").rsplit("/", 1)[-1]
    shipped = [o.identifier for o in catalog(optional_skills_dir(environ)) if o.identifier.rsplit("/", 1)[-1] == tail]
    if shipped:
        return shipped[0]
    live = [d for d in _live_dirs(local, Http(environ, policy=policy or UrlPolicy()), endpoints)()
            if d.rsplit("/", 1)[-1] == tail]
    return f"official/{live[0]}" if len(live) == 1 else None


def fetch(local: Path, environ: Mapping[str, str], identifier: str, *, name: str = "",
          policy: UrlPolicy | None = None, endpoints: Endpoints = DIRECT) -> hub_sources.Package:
    """What `hermes skills install|inspect <identifier>` fetches, in `main`'s source order: a short name resolved
    through the search first; the official optional skill of the identifier's name (here or on the live branch);
    the folder the Skills index names for an identifier it
    lists (76019320fb: never a same-named folder found by looking); otherwise the source the identifier names."""
    identifier = target(local, environ, identifier, policy=policy, endpoints=endpoints)
    optional = optional_skills_dir(environ)
    if (official := _official_named(local, environ, identifier, policy, endpoints)) is not None:
        identifier = official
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
        if row is not None and row.on_github:
            try:
                found = _from_index(row, identifier, name, hub_sources.Repositories(http, endpoints))
            except (Blocked, HttpError, TooLarge, zipfile.BadZipFile) as error:
                raise ValueError(f"Unable to fetch skill: {error}") from None
            if found is not None:
                return found
    return hub_sources.fetch(optional, identifier, environ, name=name, policy=policy, endpoints=endpoints)
