"""Optional skills. Listing the catalog only reads this installation's optional-skills/.
A preview resolves the requested package, including the few entries maintained upstream.
Both the content hash in the legacy lock file and the review revision cover every file."""

import hashlib
import io
import re
import stat
import zipfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from hermes.tools.knowledge.skills.catalog import is_excluded_path
from hermes.tools.knowledge.skills.manifest import Manifest, parse_manifest, read_manifest
from hermes.tools.net import Blocked, Http, HttpError, TooLarge, UrlPolicy, url_carries_secret


@dataclass(frozen=True, slots=True)
class Offer:
    identifier: str
    name: str
    description: str
    category: str
    upstream: str = ""
    path: str = ""


@dataclass(frozen=True, slots=True)
class Package:
    offer: Offer
    files: Mapping[str, bytes]
    revision: str
    content_hash: str

    @property
    def name(self) -> str:
        return self.offer.name if self.offer.identifier.startswith(("https://", "http://")) else (
            self.offer.identifier.rsplit("/", 1)[-1])

    @property
    def source(self) -> str:
        return "official" if self.offer.identifier.startswith("official/") else "url"


def optional_skills_dir(environ: Mapping[str, str]) -> Path:
    override = environ.get("HERMES_OPTIONAL_SKILLS", "").strip()
    return Path(override) if override else Path(__file__).resolve().parents[5] / "optional-skills"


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
    return Offer(f"official/{rel}", manifest.name or path.parent.name, manifest.description,
                 rel.rpartition("/")[0], repo, folder)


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


def _ship(relative: str) -> bool:
    return not (relative.rsplit("/", 1)[-1].startswith(".") or relative.endswith(".pyc")
                or "__pycache__" in relative.split("/"))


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


def from_archive(archive: bytes, folder: str) -> dict[str, bytes]:
    """Read only regular files under the catalog's repository subdirectory, never extract the zip."""
    files = {}
    prefix = relative_path(folder) + "/"
    total = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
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


def _fetch(offer: Offer, http: Http) -> dict[str, bytes]:
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", offer.upstream):
        raise ValueError("Invalid upstream repository in the skill catalog.")
    relative_path(offer.upstream)
    archive = http.get(f"https://codeload.github.com/{offer.upstream}/zip/HEAD").body
    return from_archive(archive, offer.path)


def _direct(identifier: str, http: Http, name: str) -> tuple[Offer, dict[str, bytes]]:
    if urlsplit(identifier).username is not None or url_carries_secret(identifier):
        raise ValueError("The skill URL would store a credential in the Hub lock file.")
    data = http.get(identifier, max_bytes=1024 * 1024).body
    manifest = parse_manifest(data)
    if not isinstance(manifest, Manifest) or not manifest.body.strip():
        raise ValueError("The URL must point directly to a SKILL.md file.")
    if not name and not manifest.name:
        raise ValueError("This skill does not declare a name. Pass --name to install it.")
    return Offer(identifier, name or manifest.name or "", manifest.description, ""), {"SKILL.md": data}


def fetch(optional: Path, identifier: str, environ: Mapping[str, str], *, name: str = "",
          policy: UrlPolicy | None = None, offline: bool = False) -> Package:
    http = Http(environ, policy=policy or UrlPolicy())
    try:
        if not offline and identifier.startswith(("https://", "http://")):
            offer, files = _direct(identifier, http, name)
        else:
            offer = _resolve(optional, identifier)
            if offer.upstream and offline:
                raise ValueError("The optional skill lives upstream.")
            folder = contained(optional, offer.identifier.removeprefix("official/"))
            files = _fetch(offer, http) if offer.upstream else _local(folder)
    except (Blocked, HttpError, TooLarge, zipfile.BadZipFile) as error:
        raise ValueError(f"Unable to fetch skill: {error}") from None
    if not files.get("SKILL.md"):
        raise ValueError("Skill package has no SKILL.md.")
    # Keep main's 16-hex content hash for check/update. The review digest also binds
    # provenance and file boundaries, so byte sequences cannot shift between files.
    legacy = hashlib.sha256()
    review = hashlib.sha256()
    for field in (offer.identifier, offer.name, offer.upstream, offer.path):
        review.update(field.encode("utf-8") + b"\x00")
    for relative, data in sorted(files.items()):
        key = relative.encode("utf-8") + b"\x00"
        legacy.update(key + data)
        review.update(key + len(data).to_bytes(8, "big"))
        review.update(data)
    return Package(offer, files, review.hexdigest(), "sha256:" + legacy.hexdigest()[:16])


def official_hash(optional: Path, identifier: str) -> str | None:
    try:
        return fetch(optional, identifier, {}, offline=True).content_hash
    except (ValueError, OSError):
        return None
