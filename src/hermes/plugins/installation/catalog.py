"""The plugin catalog: one YAML file per entry under `plugin-catalog/` (the format users and reviewers know,
kept as is), each pinning a repository to a reviewed 40-hex commit, optionally a subdirectory of it.

An entry that fails its checks is skipped, never raised: one bad file must not hide the other 2,971.
`removed.yaml` is the kill list (`main`'s 77f80d31ee): its names and repositories are refused at install.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from hermes.plugins.installation.fetch import Source
from hermes.plugins.installation.records import CatalogPin
from hermes.plugins.resources import release_root

_NAME = re.compile(r"[a-z0-9_-]{1,64}")
_SHA = re.compile(r"[0-9a-f]{40}")
TIERS = ("official", "verified", "community")


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    name: str
    repo: str
    sha: str
    description: str
    maintainer: str
    tier: str = "community"
    category: str = ""
    version: str = ""
    subdir: str = ""
    tools: tuple[str, ...] = ()
    title: str = ""
    image: str = ""                     # the card art the Market draws (https only)
    docs_url: str = ""
    screenshots: tuple[str, ...] = ()
    default: bool = False               # every home gets it once (`default: true`, or a `">=X"` spec that holds here)
    platforms: tuple[str, ...] = ()     # `linux`, `macos`, `windows`; empty: every OS

    def source(self) -> Source:
        return Source("git", self.repo, revision=self.sha, subdir=self.subdir, catalog=self.name)

    def pin(self) -> CatalogPin:
        return CatalogPin(self.name, self.repo, self.tier, self.sha, self.sha)


def default_dir() -> Path:
    """The catalog shipped with this checkout (`<repo>/plugin-catalog`)."""
    return release_root() / "plugin-catalog"


def parse_entry(raw: Any) -> CatalogEntry | None:
    if not isinstance(raw, dict):
        return None
    name, repo, sha = raw.get("name"), raw.get("repo"), raw.get("sha")
    if not (isinstance(name, str) and _NAME.fullmatch(name) and isinstance(repo, str) and repo.startswith("https://")
            and isinstance(sha, str) and _SHA.fullmatch(sha)):
        return None
    subdir = raw.get("subdir") if isinstance(raw.get("subdir"), str) else ""
    if subdir and (subdir.startswith("/") or ".." in Path(subdir).parts):
        return None
    caps = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    tools = tuple(t for t in caps.get("provides_tools") or () if isinstance(t, str))
    tier = raw.get("tier") if raw.get("tier") in TIERS else "community"
    shots = raw.get("screenshots") if isinstance(raw.get("screenshots"), list) else []
    systems = raw.get("platforms") if isinstance(raw.get("platforms"), list) else []
    return CatalogEntry(name, repo, sha, _text(raw.get("description")), _text(raw.get("maintainer")), tier,
                        _text(raw.get("category")), _text(raw.get("version")), subdir, tools, _text(raw.get("title")),
                        _https(raw.get("image")), _https(raw.get("docs_url")),
                        tuple(url for url in map(_https, shots) if url), _default_here(raw.get("default")),
                        tuple(s for s in systems if isinstance(s, str)))


# One clause of a `default: ">=X"` spec (`main`'s comparator: a typo is no default).
_SPEC_CLAUSE = re.compile(r"\s*(>=|<=|==|!=|>|<)\s*(\d+(?:\.\d+)*)\s*")


def _default_here(raw: Any) -> bool:
    """`default: true`, or `default: ">=X"` (a default from Hermes X on: `main` uses it so a plugin replacing a
    platform an older core still bundles is a default only on the release that dropped it), judged against this
    build's version as `main` judges `requires_hermes`: a build with no release version passes."""
    if raw is True:
        return True
    if not isinstance(raw, str) or not raw.strip():
        return False
    clauses = [_SPEC_CLAUSE.fullmatch(clause) for clause in raw.split(",")]
    if not all(clauses):
        return False
    running = _running_version()
    return running is None or all(_holds(running, m[1], _numbers(m[2])) for m in clauses if m)


def _numbers(text: str) -> tuple[int, ...]:
    parts = tuple(int(p) for p in text.split("."))
    return parts + (0,) * (3 - len(parts))


def _running_version() -> tuple[int, ...] | None:
    """This build's release version, or None for a build that has none (a checkout's `0.0.0`, as `main`'s
    checkouts report `unknown`)."""
    from importlib import metadata

    try:
        found = re.match(r"\d+(?:\.\d+)*", metadata.version("hermes-agent"))
    except metadata.PackageNotFoundError:
        return None
    version = _numbers(found[0]) if found else None
    return None if version is None or not any(version) else version


def _holds(running: tuple[int, ...], op: str, target: tuple[int, ...]) -> bool:
    return {">=": running >= target, "<=": running <= target, "==": running == target, "!=": running != target,
            ">": running > target, "<": running < target}[op]


def _https(value: Any) -> str:
    """A link the desktop may load: an https URL, or nothing."""
    return value.strip() if isinstance(value, str) and value.strip().startswith("https://") else ""


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _load(path: Path) -> Any:
    from hermes.core.config.yaml import YamlError, parse

    try:
        return parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, YamlError):
        return None


def entries(directory: Path | None = None) -> Iterator[CatalogEntry]:
    """Every valid entry, by name."""
    directory = directory or default_dir()
    try:
        paths = sorted(p for p in directory.glob("*.yaml") if p.name != "removed.yaml")
    except OSError:
        return
    for path in paths:
        entry = parse_entry(_load(path))
        if entry is not None:
            yield entry


def find(name: str, directory: Path | None = None) -> CatalogEntry | None:
    if not _NAME.fullmatch(name):
        return None
    path = (directory or default_dir()) / f"{name}.yaml"
    entry = parse_entry(_load(path)) if path.is_file() else None
    return entry if entry is not None and entry.name == name else None


def catalog_entry(name: str) -> CatalogEntry | None:
    """The shipped catalog's entry for *name*, or None (read from this checkout only, never the network)."""
    return find(name)


def removed(directory: Path | None = None) -> dict[str, str]:
    """Recalled names and repositories -> the reason."""
    data = _load((directory or default_dir()) / "removed.yaml")
    out: dict[str, str] = {}
    for item in (data or {}).get("removed") or () if isinstance(data, dict) else ():
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            reason = _text(item.get("reason")) or "recalled from the catalog"
            out[item["name"]] = reason
            if isinstance(item.get("repo"), str):
                out[_repo_key(item["repo"])] = reason
    return out


def _repo_key(repo: str) -> str:
    """`host/owner/repo` lowercased without scheme, `www.` or `.git` (`main`'s normalisation)."""
    text = re.sub(r"^(https?://|ssh://|git@)", "", repo.strip().lower()).replace(":", "/", 1)
    return text.removeprefix("www.").removesuffix("/").removesuffix(".git")


def recalled(name: str, repo: str, directory: Path | None = None) -> str | None:
    table = removed(directory)
    return table.get(name) or (table.get(_repo_key(repo)) if repo else None)


def search(term: str, directory: Path | None = None) -> list[CatalogEntry]:
    words = term.lower().split()
    out = []
    for entry in entries(directory):
        haystack = " ".join((entry.name, entry.title, entry.description, " ".join(entry.tools))).lower()
        if all(word in haystack for word in words):
            out.append(entry)
    return out


@lru_cache(maxsize=2)
def _release(directory: Path, modified: int) -> tuple[CatalogEntry, ...]:
    """Cache only the shipped YAML index. Review and install always resolve the pin afresh."""
    return tuple(entries(directory))


def _included() -> Iterator[CatalogEntry]:
    from hermes.plugins.runtime import discover

    for folder in sorted(discover.ports_root().glob("*/plugin.toml")):
        found = discover.read(folder.parent, discover.Origin.PORT)
        if not found or not found.manifest or found.problems:
            continue
        plugin = found.manifest
        yield CatalogEntry(plugin.id, "", "", plugin.description, "", "included", version=plugin.version,
                           title=plugin.name, tools=tuple(tool.name for tool in plugin.tools))


def _dressed(port: CatalogEntry, listed: CatalogEntry | None) -> CatalogEntry:
    if listed is None:
        return port
    return replace(port, category=port.category or listed.category, image=listed.image, docs_url=listed.docs_url,
                   screenshots=listed.screenshots)


def offers(query: str, tier: str) -> list[CatalogEntry]:
    """Catalog browsing needs no network, credentials or imports from the plugin being shown."""
    directory = default_dir()
    blocked = removed(directory)
    listed = {entry.name: entry for entry in _release(directory, directory.stat().st_mtime_ns)} \
        if directory.is_dir() else {}
    # An included port shows as its catalogue entry does (category, art, docs) where its manifest says nothing.
    ports = {entry.name: _dressed(entry, listed.get(entry.name)) for entry in _included()}
    rows = list(ports.values())
    if tier != "included":
        rows.extend(entry for entry in listed.values()
                    if entry.name not in ports and _repo_key(entry.repo) not in blocked)
    words = query.casefold().split()
    matches = []
    for entry in rows:
        if entry.name in blocked or tier not in ("all", entry.tier):
            continue
        text = " ".join((entry.name, entry.title, entry.category, entry.maintainer,
                         entry.description, *entry.tools)).casefold()
        if all(word in text for word in words):
            matches.append(entry)
    ranks = ("included", *TIERS)
    return sorted(matches, key=lambda row: (row.name != query.strip().casefold(), ranks.index(row.tier), row.name))
