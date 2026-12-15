"""Optional skills. Listing the catalog only reads this installation's optional-skills/.
A preview resolves the requested package, including the few entries maintained upstream.
Both the content hash in the legacy lock file and the review revision cover every file."""

import dataclasses
import hashlib
import io
import json
import re
import stat
import threading
import time
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, urlunsplit

from hermes.core.units import Seconds, seconds
from hermes.tools.knowledge.skills import hub_registries
from hermes.tools.knowledge.skills.catalog import is_excluded_path
from hermes.tools.knowledge.skills.manifest import Manifest, parse_manifest, read_manifest
from hermes.tools.net import DIRECT, Blocked, Endpoints, Http, HttpError, TooLarge, UrlPolicy, url_carries_secret

TRUSTED_REPOS = frozenset({"openai/skills", "anthropics/skills", "huggingface/skills", "nvidia/skills",
                      "wandb/skills", "qdrant/skills", "pinecone-io/skills", "makenotion/skills",
                      "airtable/skills", "shopify/shopify-ai-toolkit"})


@dataclass(frozen=True, slots=True)
class Offer:
    identifier: str
    name: str
    description: str
    category: str
    upstream: str = ""
    path: str = ""
    source: str = "official"
    metadata: Mapping[str, object] = dataclasses.field(default_factory=dict, compare=False)  # lock row `metadata`
    tags: tuple[str, ...] = dataclasses.field(default=(), compare=False)   # `metadata.hermes.tags`
    rated: str = ""   # the trust a search source states for it (the Skills index, a registry); "" to derive it

    @property
    def trust(self) -> str:
        if self.rated:
            return self.rated
        if self.source == "official":
            return "trusted" if self.upstream else "builtin"
        return "trusted" if self.upstream.lower() in TRUSTED_REPOS else "community"


@dataclass(frozen=True, slots=True)
class Package:
    offer: Offer
    files: Mapping[str, bytes]
    revision: str
    content_hash: str
    override: str = ""

    @property
    def name(self) -> str:
        if self.override:
            return self.override
        if self.source == "official" and self.offer.upstream:   # a catalog stub: the upstream folder's name
            return self.offer.path.rstrip("/").rsplit("/", 1)[-1] or self.offer.upstream.rsplit("/", 1)[-1]
        named = self.offer.identifier.startswith(("https://", "http://")) or self.source in hub_registries.REGISTRIES
        return self.offer.name if named else self.offer.identifier.rsplit("/", 1)[-1]

    @property
    def source(self) -> str:
        return self.offer.source


def optional_skills_dir(environ: Mapping[str, str]) -> Path:
    override = environ.get("HERMES_OPTIONAL_SKILLS", "").strip()
    from hermes.core.paths import shipped_resources

    return Path(override) if override else shipped_resources() / "optional-skills"


def relative_path(value: object) -> str:
    """A relative POSIX path, refusing traversal, drive and stream names."""
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("Empty or invalid path")
    text = value.strip().replace("\\", "/")
    parts = PurePosixPath(text).parts
    if text.startswith("/") or not parts or ".." in parts or any(":" in part for part in parts):
        raise ValueError(f"Unsafe path: {value}")
    return "/".join(parts)


def contained(root: Path, relative: str) -> Path:
    target = root
    for part in relative_path(relative).split("/"):
        target = target / part
        if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
            raise ValueError(f"Refusing to follow a link: {relative}")
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Outside the skills directory: {relative}")
    return target


def install_dir(skills: Path, install_path: object, name: str) -> Path:
    relative = relative_path(install_path)
    parts = relative.split("/")
    if parts[-1] != name or any(p.startswith(".") for p in parts) or is_excluded_path(relative, root=skills):
        raise ValueError(f"Unsafe install path: {relative}")
    return contained(skills, relative)


def _offer(optional: Path, path: Path) -> Offer | None:
    rel = path.parent.relative_to(optional).as_posix()
    if rel == "." or is_excluded_path(path.relative_to(optional), root=optional):
        return None
    try:
        checked = contained(optional, f"{rel}/SKILL.md")
        manifest = read_manifest(checked, lenient=True)
    except (ValueError, OSError):
        return None
    if not isinstance(manifest, Manifest):
        return None
    raw = manifest.hermes.get("upstream")
    repo, folder = "", ""
    if isinstance(raw, dict) and raw.get("repo") and raw.get("path"):
        repo, folder = str(raw["repo"]).strip("/"), str(raw["path"]).strip("/")
    tags = manifest.hermes.get("tags")
    return Offer(f"official/{rel}", manifest.name or path.parent.name, manifest.description,
                 rel.rpartition("/")[0], repo, folder,
                 tags=tuple(str(t) for t in tags) if isinstance(tags, list) else ())


def catalog(optional: Path) -> Iterator[Offer]:
    for path in sorted(optional.rglob("SKILL.md")):
        if (offer := _offer(optional, path)) is not None:
            yield offer


def _resolve(optional: Path, identifier: str) -> Offer:
    relative = relative_path(identifier.removeprefix("official/"))
    path = contained(optional, relative) / "SKILL.md"
    if path.is_file() and (found := _offer(optional, path)):
        return found
    name = relative.rsplit("/", 1)[-1]
    matches = [o for o in catalog(optional) if o.identifier.endswith("/" + name) or o.name == name]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError("Several skills match. Use a full identifier: " + ", ".join(m.identifier for m in matches))
    raise ValueError(f"No matching official skill: {identifier}")


OFFICIAL_REPO = "NousResearch/hermes-agent"
_OPTIONAL_PREFIX = "optional-skills/"
LIVE_DESCRIPTION = "Official optional skill (from live repo; run install to fetch)"


@dataclass(frozen=True, slots=True)
class TreeEntry:
    path: str
    regular: bool   # a file blob, not a link or a folder


class LiveOfficial:
    """The optional skills on the official repository's live default branch, which a release lags (`main`'s
    OptionalSkillSource live-repo fallback): listed by one GitHub tree call, a skill's files read at that tree."""

    def __init__(self, http: Http, endpoints: Endpoints) -> None:
        self.http, self.endpoints = http, endpoints
        self._tree: tuple[str, tuple[TreeEntry, ...]] | None = None

    def _json(self, url: str) -> object:
        body = self.http.get(self.endpoints.url(url), headers={"Accept": "application/vnd.github.v3+json"},
                             timeout=30, max_bytes=64 * 1024 * 1024).body
        return json.loads(body)

    def tree(self) -> tuple[str, tuple[TreeEntry, ...]]:
        """(revision, entries) of the default branch. ValueError when it cannot be read whole (`main` gives up on a
        truncated tree too)."""
        if self._tree is None:
            try:
                repo = self._json(f"https://api.github.com/repos/{OFFICIAL_REPO}")
                branch = repo.get("default_branch") if isinstance(repo, dict) else None
                data = self._json(f"https://api.github.com/repos/{OFFICIAL_REPO}/git/trees/"
                                  f"{branch if isinstance(branch, str) and branch else 'main'}?recursive=1")
            except (Blocked, HttpError, TooLarge, ValueError) as error:
                raise ValueError(f"The official repository cannot be read: {error}") from None
            items = data.get("tree") if isinstance(data, dict) and not data.get("truncated") else None
            if not isinstance(items, list):
                raise ValueError("The official repository's file list is incomplete.")
            sha = data.get("sha") if isinstance(data, dict) else None
            self._tree = (sha if isinstance(sha, str) else "", tuple(
                TreeEntry(item["path"], item.get("type") == "blob" and item.get("mode") != "120000")
                for item in items if isinstance(item, dict) and isinstance(item.get("path"), str)))
        return self._tree

    def dirs(self) -> list[str]:
        """Every `category/skill` folder with a SKILL.md under optional-skills/ on the live branch."""
        found = []
        for entry in self.tree()[1]:
            if entry.regular and entry.path.startswith(_OPTIONAL_PREFIX) and entry.path.endswith("/SKILL.md"):
                relative = entry.path[len(_OPTIONAL_PREFIX):-len("/SKILL.md")]
                if relative and not is_excluded_path(relative + "/SKILL.md"):
                    found.append(relative)
        return sorted(found)

    def files(self, relative: str) -> dict[str, bytes]:
        """The skill's whole folder, byte for byte (install scripts, LICENSE and tests too)."""
        revision, entries = self.tree()
        prefix = f"{_OPTIONAL_PREFIX}{relative}/"
        files = {}
        for entry in entries:
            if not entry.path.startswith(prefix) or not entry.regular:
                continue
            inside = entry.path[len(prefix):]
            base = inside.rsplit("/", 1)[-1]
            if base.startswith(".") or base.endswith(".pyc") or "__pycache__" in inside.split("/"):
                continue
            files[relative_path(inside)] = self.http.get(self.endpoints.url(
                f"https://raw.githubusercontent.com/{OFFICIAL_REPO}/{revision}/{entry.path}"),
                max_bytes=8 * 1024 * 1024).body
        return files


def _live_official(identifier: str, http: Http, endpoints: Endpoints) -> tuple[Offer, dict[str, bytes]]:
    """An optional skill that landed on the live branch after this install was cut: by `category/skill`, else by a
    unique folder name. A catalog stub there (metadata.hermes.upstream) installs its upstream folder, as trusted."""
    live = LiveOfficial(http, endpoints)
    relative = relative_path(identifier.removeprefix("official/").strip("/"))
    dirs = live.dirs()
    if relative not in dirs:
        matches = [d for d in dirs if d.rsplit("/", 1)[-1] == relative.rsplit("/", 1)[-1]]
        if len(matches) != 1:
            raise ValueError(f"No matching official skill: {identifier}")
        relative = matches[0]
    files = live.files(relative)
    manifest = parse_manifest(files.get("SKILL.md", b""), lenient=True)
    upstream = manifest.hermes.get("upstream") if isinstance(manifest, Manifest) else None
    if isinstance(upstream, dict) and (pointer := _pointer(upstream)) is not None:
        found = Repositories(http, endpoints).folder("/".join(pointer))
        if found is None:
            raise ValueError(f"No matching official skill: {identifier}")
        repo, folder, files = found
        return Offer(f"official/{relative}", relative.rsplit("/", 1)[-1], "", relative.rpartition("/")[0], repo,
                     folder), files
    name = manifest.name if isinstance(manifest, Manifest) and manifest.name else relative.rsplit("/", 1)[-1]
    description = manifest.description if isinstance(manifest, Manifest) else ""
    return Offer(f"official/{relative}", name, description, relative.rpartition("/")[0]), files


def _pointer(upstream: Mapping[object, object]) -> tuple[str, str] | None:
    """`main`'s upstream pointer: `repo` exactly owner/name, `path` a clean relative path."""
    repo, path = str(upstream.get("repo", "")).strip().strip("/"), str(upstream.get("path", "")).strip().strip("/")
    if not repo or repo.count("/") != 1 or not path:
        return None
    try:
        return repo, relative_path(path)
    except ValueError:
        return None


def _ship(relative: str) -> bool:
    return not (relative.endswith(".pyc") or any(p.startswith(".") or p == "__pycache__"
                                                for p in relative.split("/")))


def _local(folder: Path) -> dict[str, bytes]:
    files = {}
    for path in folder.rglob("*"):
        relative = path.relative_to(folder).as_posix()
        if not _ship(relative):
            continue
        checked = contained(folder, relative)
        if checked.is_file():
            files[relative] = checked.read_bytes()
    return files


def from_archive(archive: bytes, folder: str, *, discover: bool = False) -> dict[str, bytes]:
    """Read only regular files under the catalog's repository subdirectory, never extract the zip."""
    files = {}
    prefix = relative_path(folder) + "/" if folder else ""
    total = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        if discover:
            paths = [p.partition("/")[2] for p in package.namelist()]
            if prefix + "SKILL.md" not in paths:
                matches = [p.removesuffix("SKILL.md") for p in paths if p.endswith("/" + prefix + "SKILL.md")]
                if len(matches) == 1:
                    prefix = matches[0]
                elif not matches and "SKILL.md" in paths:
                    prefix = ""
                else:
                    raise ValueError("Unable to resolve one matching skill in this repository.")
        for member in package.infolist():
            path = member.filename.partition("/")[2]
            if not path.startswith(prefix) or member.is_dir():
                continue
            relative = relative_path(path.removeprefix(prefix))
            if stat.S_ISLNK(member.external_attr >> 16) or relative in files:
                raise ValueError(f"Link or duplicate file in skill: {relative}")
            if not _ship(relative):
                continue
            total += member.file_size
            if total > 64 * 1024 * 1024:
                raise ValueError("Skill exceeds 64 MiB.")
            files[relative] = package.read(member)
    return files


def github_offer(identifier: str, name: str = "", description: str = "") -> Offer:
    prefix, _, body = identifier.partition("/")
    if prefix not in ("github", "skills-sh", "skills.sh"):
        body, prefix = identifier, "github"
    if relative_path(body) != body or any(ord(c) < 32 for c in body):
        raise ValueError("Invalid GitHub skill path.")
    parts = body.split("/")
    repo = "/".join(parts[:2])
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo):
        raise ValueError("Use owner/repository/path for a GitHub skill.")
    path = "/".join(parts[2:])
    source = "github" if prefix == "github" else "skills-sh"
    return Offer(f"{source}/{body}", name or parts[-1], description, "", repo, path, source)


def _archive(repo: str, http: Http, endpoints: Endpoints, timeout: Seconds | None = None) -> bytes:
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo):
        raise ValueError("Invalid upstream repository in the skill catalog.")
    relative_path(repo)
    return http.get(endpoints.url(f"https://codeload.github.com/{repo}/zip/HEAD"), timeout=timeout).body


def _fetch(offer: Offer, http: Http, endpoints: Endpoints) -> dict[str, bytes]:
    return from_archive(_archive(offer.upstream, http, endpoints), offer.path, discover=offer.source == "skills-sh")


_GENERIC = (["skills"], [".agents/skills"], [".claude/skills"])


class Budget:
    """The time a search may still spend: every request's timeout is cut to it."""

    def __init__(self, length: Seconds, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._end = clock, clock() + length

    def left(self) -> float:
        return max(0.0, self._end - self._clock())

    def timeout(self, most: float) -> float:
        return min(most, self.left())


class Repositories:
    """GitHub repositories read for one fetch or search, each archive downloaded once (also by several threads), a
    failed download not asked for again; with a *budget*, no download outlasts it."""

    def __init__(self, http: Http, endpoints: Endpoints, budget: Budget | None = None) -> None:
        self.http, self.endpoints, self.budget = http, endpoints, budget
        self.archives: dict[str, bytes | HttpError | TooLarge | OSError] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()

    def archive(self, repo: str) -> bytes:
        with self._lock:
            lock = self._locks.setdefault(repo, threading.Lock())
        with lock:
            if repo not in self.archives:
                try:
                    if self.budget is not None and self.budget.left() <= 0:
                        raise TimeoutError(f"no time left to download {repo}")
                    timeout = seconds(15.0 if self.budget is None else self.budget.timeout(15.0))
                    self.archives[repo] = _archive(repo, self.http, self.endpoints, timeout)
                except (HttpError, TooLarge, OSError) as error:
                    self.archives[repo] = error
            kept = self.archives[repo]
        if isinstance(kept, bytes):
            return kept
        raise kept

    def folder(self, github_id: str) -> tuple[str, str, dict[str, bytes]] | None:
        """`owner/repo/path` (`owner/repo/` is the repository root): (repo, path, files), or None when that folder
        holds no SKILL.md (`main`'s GitHubSource.fetch)."""
        offer = github_offer("github/" + github_id.rstrip("/"))
        try:
            files = from_archive(self.archive(offer.upstream), offer.path)
        except HttpError:
            return None
        return (offer.upstream, offer.path, files) if files.get("SKILL.md") else None

    def find(self, repo: str, slug: str) -> str | None:
        """Where a skills.sh skill sits in its repository (`main`'s _find_skill_in_repo_tree, then
        _find_repo_root_skill): the first folder named *slug*, else a lone generic folder (`skills/`), else a
        SKILL.md that is the only one and sits at the root. A lone folder with another name is another skill."""
        try:
            with zipfile.ZipFile(io.BytesIO(self.archive(repo))) as package:
                skill_mds = sorted(m.filename.partition("/")[2] for m in package.infolist()
                                   if not m.is_dir() and not stat.S_ISLNK(m.external_attr >> 16)
                                   and ("/" + m.filename.partition("/")[2]).endswith("/SKILL.md"))
        except (HttpError, zipfile.BadZipFile):
            return None
        for path in skill_mds:
            if path == f"{slug}/SKILL.md" or path.endswith(f"/{slug}/SKILL.md"):
                return f"{repo}/{path.removesuffix('/SKILL.md')}"
        folders = [path.removesuffix("SKILL.md").rstrip("/") for path in skill_mds]
        if folders in _GENERIC:
            return f"{repo}/{folders[0]}"
        return f"{repo}/" if skill_mds == ["SKILL.md"] else None


WELL_KNOWN = "/.well-known/skills"


@dataclass(frozen=True, slots=True)
class WellKnown:
    """A skill a site lists in `<base>/index.json` (`/.well-known/skills/` by convention), its files under
    `<base>/<skill>/` (`main`'s well-known source)."""

    base_url: str
    skill: str

    @property
    def index_url(self) -> str:
        return f"{self.base_url}/index.json"

    @property
    def skill_url(self) -> str:
        return f"{self.base_url}/{self.skill}"

    @property
    def identifier(self) -> str:
        return f"well-known:{self.base_url.rstrip('/')}/{self.skill}"


def well_known(identifier: str) -> WellKnown | None:
    """`well-known:<base>/<skill>` (what the lock records, for an index at any path), a URL under
    `/.well-known/skills/` (the skill's folder or its SKILL.md), or `<base>/index.json#<skill>`."""
    raw = identifier.removeprefix("well-known:")
    explicit = raw != identifier
    if not raw.startswith(("http://", "https://")):
        return None
    parts = urlsplit(raw)
    clean = urlunsplit(parts._replace(fragment=""))
    if clean.endswith("/index.json"):
        return WellKnown(clean.removesuffix("/index.json"), parts.fragment) if parts.fragment else None
    skill_url = clean.removesuffix("/SKILL.md") if clean.endswith("/SKILL.md") else clean.rstrip("/")
    if not explicit and WELL_KNOWN + "/" not in skill_url:
        return None
    base, _, skill = skill_url.rpartition("/")
    return WellKnown(base, skill) if base and skill else None


def well_known_index(query: str) -> str | None:
    """The index a search for a site's URL reads (`<site>/.well-known/skills/index.json`)."""
    query = query.strip()
    if not query.startswith(("http://", "https://")):
        return None
    if query.endswith("/index.json"):
        return query
    if WELL_KNOWN + "/" in query:
        return query.split(WELL_KNOWN + "/", 1)[0] + WELL_KNOWN + "/index.json"
    return query.rstrip("/") + WELL_KNOWN + "/index.json"


def well_known_entries(index_url: str, http: Http) -> list[Mapping[str, object]]:
    """The index's `skills` rows (an index that is not JSON with a `skills` list has none)."""
    try:
        data = json.loads(http.get(index_url, max_bytes=4 * 1024 * 1024).body)
    except ValueError:
        return []
    skills = data.get("skills") if isinstance(data, dict) else None
    return [row for row in skills if isinstance(row, dict)] if isinstance(skills, list) else []


def well_known_offer(base_url: str, row: Mapping[str, object], *, description: str = "") -> Offer:
    target = WellKnown(base_url, str(row.get("name") or ""))
    files = row.get("files")
    return Offer(target.identifier, target.skill, description or str(row.get("description") or ""), "",
                 source="well-known", metadata={"index_url": target.index_url, "base_url": base_url,
                                                "endpoint": target.skill_url,
                                                "files": files if isinstance(files, list) and files else ["SKILL.md"]})


def _well_known(target: WellKnown, http: Http) -> tuple[Offer, dict[str, bytes]]:
    if relative_path(target.skill) != target.skill or "/" in target.skill:
        raise ValueError(f"Unsafe skill name: {target.skill}")
    row = next((r for r in well_known_entries(target.index_url, http) if r.get("name") == target.skill), None)
    if row is None:
        raise ValueError(f"{target.index_url} lists no skill named {target.skill!r}.")
    offer = well_known_offer(target.base_url, row)
    files: dict[str, bytes] = {}
    listed_files = offer.metadata["files"]
    for listed in listed_files if isinstance(listed_files, list) else ():
        if not isinstance(listed, str) or not listed:
            continue
        relative = relative_path(listed)
        files[relative] = http.get(f"{target.skill_url}/{relative}", max_bytes=8 * 1024 * 1024).body
    return offer, files


def _safe(relative: str) -> bool:
    try:
        return relative_path(relative) == relative
    except ValueError:
        return False


def _registry(registry: str, identifier: str, http: Http, endpoints: Endpoints) -> tuple[Offer, dict[str, bytes]]:
    """A ClawHub, LobeHub or browse.sh skill; file names that leave the skill are dropped (`main`'s rule for
    archive members)."""
    metadata: dict[str, object] = {}
    if registry == "clawhub":
        recorded, name, files = hub_registries.clawhub(identifier, http, endpoints)
    elif registry == "lobehub":
        recorded, name, files = hub_registries.lobehub(identifier, http, endpoints)
    else:
        recorded, name, files, metadata = hub_registries.browse_sh(identifier, http, endpoints)
    if not _safe(name) or "/" in name:
        raise ValueError(f"Unsafe skill name: {name}")
    return (Offer(recorded, name, "", "", source=registry, metadata=metadata),
            {relative: data for relative, data in files.items() if _safe(relative)})


def _direct(identifier: str, http: Http, name: str) -> tuple[Offer, dict[str, bytes]]:
    if urlsplit(identifier).username is not None or url_carries_secret(identifier):
        raise ValueError("The skill URL would store a credential in the Hub lock file.")
    data = http.get(identifier, max_bytes=1024 * 1024).body
    manifest = parse_manifest(data)
    if not isinstance(manifest, Manifest) or not manifest.body.strip():
        raise ValueError("The URL must point directly to a SKILL.md file.")
    if not name and not manifest.name:
        raise ValueError("This skill does not declare a name. Pass --name to install it.")
    return Offer(identifier, name or manifest.name or "", manifest.description, "", source="url"), {"SKILL.md": data}


def fetch(optional: Path, identifier: str, environ: Mapping[str, str], *, name: str = "",
          policy: UrlPolicy | None = None, offline: bool = False, endpoints: Endpoints = DIRECT) -> Package:
    http = Http(environ, policy=policy or UrlPolicy())
    try:
        if not offline and (target := well_known(identifier)) is not None:
            offer, files = _well_known(target, http)
        elif not offline and (registry := hub_registries.registry_of(identifier)) is not None:
            offer, files = _registry(registry, identifier, http, endpoints)
        elif not offline and identifier.startswith(("https://", "http://")):
            offer, files = _direct(identifier, http, name)
        elif not offline and "/" in identifier and not identifier.startswith("official/"):
            offer = github_offer(identifier)
            files = _fetch(offer, http, endpoints)
        else:
            try:
                offer = _resolve(optional, identifier)
            except ValueError:
                if offline:
                    raise
                # Not in this install: it may have landed on the live branch since (`main`'s live-repo fallback).
                offer, files = _live_official(identifier, http, endpoints)
            else:
                if offer.upstream and offline:
                    raise ValueError("The optional skill lives upstream.")
                folder = contained(optional, offer.identifier.removeprefix("official/"))
                files = _fetch(offer, http, endpoints) if offer.upstream else _local(folder)
    except (Blocked, HttpError, TooLarge, zipfile.BadZipFile) as error:
        raise ValueError(f"Unable to fetch skill: {error}") from None
    return package(offer, files, name)


def package(offer: Offer, files: Mapping[str, bytes], name: str = "") -> Package:
    """The package of *offer*'s *files*, installed under *name* when one is given."""
    if not files.get("SKILL.md"):
        raise ValueError("Skill package has no SKILL.md.")
    # Keep main's 16-hex content hash for check/update. The review digest also binds
    # provenance and file boundaries, so byte sequences cannot shift between files.
    legacy = hashlib.sha256()
    review = hashlib.sha256()
    for field in (offer.identifier, offer.name, offer.upstream, offer.path, name):
        review.update(field.encode("utf-8") + b"\x00")
    for relative, data in sorted(files.items()):
        key = relative.encode("utf-8") + b"\x00"
        legacy.update(key + data)
        review.update(key + len(data).to_bytes(8, "big"))
        review.update(data)
    return Package(offer, files, review.hexdigest(), "sha256:" + legacy.hexdigest()[:16], name)


def pinned_identifier(source: str, identifier: str) -> str:
    """A bare name in a legacy lock belongs to the recorded registry alone."""
    if source == "official":
        return "official/" + relative_path(identifier.removeprefix("official/"))
    if source == "url" and identifier.startswith(("https://", "http://")):
        return identifier
    if source == "well-known" and (target := well_known(identifier)) is not None:
        return target.identifier
    if source == "clawhub" and (parsed := hub_registries.clawhub_id(identifier)) is not None:
        return f"clawhub/@{parsed[1]}/{parsed[0]}" if parsed[1] else f"clawhub/{parsed[0]}"
    if source in ("lobehub", "browse-sh"):
        return identifier if identifier.startswith(source + "/") else f"{source}/{identifier}"
    if source in ("github", "skills.sh", "skills-sh"):
        kind = "github" if source == "github" else "skills-sh"
        body = identifier.removeprefix(source + "/").removeprefix(kind + "/")
        return github_offer(f"{kind}/{body}").identifier
    raise ValueError(f"Unsupported skill source: {source!r}")


def official_hash(optional: Path, identifier: str) -> str | None:
    try:
        return fetch(optional, identifier, {}, offline=True).content_hash
    except (ValueError, OSError):
        return None
