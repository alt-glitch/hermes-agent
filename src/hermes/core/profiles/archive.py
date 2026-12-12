"""A profile home as a portable `.tar.gz`, and back.

Export copies the home to a private staging tree, leaving out credential stores, caches and
runtime state, masks secret-shaped text in what remains, and writes the archive atomically.
Import reads the archive's one top-level directory, refuses any member that could land outside
it (absolute or `..` paths, hard links, devices, escaping symlinks), and publishes the tree as a
new profile through `ProfileStore.create`.
"""

import json
import os
import posixpath
import re
import shutil
import stat
import tarfile
import tempfile
import time
import uuid
from contextlib import suppress
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.tokens import AliasToken, ValueToken

from hermes.core import fs, paths, platform
from hermes.core import home as homes
from hermes.core.config import yaml
from hermes.core.profiles import names, private
from hermes.core.redact import Mode, Redactor

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


# --- what an export leaves out: on-disk names, a user-visible contract --------------------------

# The default profile is the Hermes root, which also holds the install, other profiles and runtime
# state: only these root entries are profile data.
_DEFAULT_ROOT_KEEP = frozenset({
    "config.yaml", "SOUL.md", "MEMORY.md", "USER.md", "todo.json", "system_prompt.md", "AGENTS.md", "CLAUDE.md",
    ".cursorrules", "desktop.json", "skills", "cron", "scripts", "sessions", "plugins", "memories", "knowledge",
    "preferences",
})
_NPM_FILES = frozenset({"package.json", "package-lock.json"})  # left out of a default export at any depth
_RUNTIME_ROOT = frozenset({"installs", "tools", "cache"})  # managed runtimes: per machine, never carried
_OS_CREDENTIALS = (".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure", ".config/gh", ".config/gcloud", ".envrc")
# Dropped wherever they sit (a skill copied from a home carries its `.ssh`), matched on trailing parts.
_ANYWHERE = tuple(tuple(store.split("/")) for store in ("auth.json", ".env", "bot-desktop", *_OS_CREDENTIALS))
# A named profile's credential stores and recovery copies, relative to its home, matched case-folded
# as the path or any ancestor of it.
_PRIVATE = tuple(tuple(store.casefold().split("/")) for store in (
    "auth.json", "auth/google_oauth.json", ".env", ".op.env", "npmrc", ".anthropic_oauth.json", "google_token.json",
    "google_oauth_pending.json", "google_client_secret.json", "google_chat_user_tokens",
    "google_chat_user_client_secret.json", "google_chat_user_oauth_pending.json", "google_chat_user_token.json",
    "google_chat_user_oauth_pending", "slack_tokens.json", "honcho.json", "mem0.json", "webhook_subscriptions.json",
    "teams_pipeline_store.json", "mcp-tokens", "vault", "pairing", "platforms/pairing", "whatsapp/session",
    "platforms/whatsapp/session", "matrix/store", "platforms/matrix/store", "backend_migration", "browser-profile",
    "browser_auth", "bot-desktop", "webapp", "browser-profiles", "browser_profiles", "feishu_comment_pairing.json",
    "bws_cache.json", "bws_cache.enc.json", "op_cache.json", "photon-sidecar.json", "cache/bws_cache.json",
    "cache/bws_cache.enc.json", "cache/op_cache.json", "runtime/photon-sidecar.json",
    "workspace/meetings/node_token.json", "weixin/accounts", ".copilot_jwt.json", "proxy", "chrome-debug", "home",
    "backups", "state-snapshots", "backend_migration.json", "gateway-connections.json",
    "gateway-connection-tokens.json", *_OS_CREDENTIALS,
))
# Copies writers leave beside a store at the home's top. A hand-named `config.yaml.<note>` is the
# user's and ships (scrubbed); only the writers' own backup names are left out.
_STORE_COPY = re.compile(
    r"auth\.json\..+|\.env\.bak.*|gateway-connections?(?:-tokens)?\.json\..+"
    r"|config\.yaml\.(?:bak-\d{8}t\d{6}z(?:\.\d+)?|bak\.\d+|corrupt\..*|bak-pre-migrate-.*)")
_UNCOPYABLE_SUFFIXES = (".sock", ".tmp", ".pyc", ".pyo")

# Text files whose secret-shaped strings are masked in the staged copy; binaries are left alone.
_SCRUB_SUFFIXES = frozenset({
    ".md", ".txt", ".yaml", ".yml", ".json", ".jsonl", ".toml", ".ini", ".cfg", ".conf", ".py", ".sh", ".bash",
    ".zsh", ".js", ".ts", ".tsx", ".jsx", ".css", ".html", ".xml", ".csv",
})

_EXPORT_DIR = "profile-exports"
_NO_SAFE_DESTINATION = (
    "No safe automatic export destination: every candidate directory is inside a Git checkout. Provide an explicit "
    "output path outside the checkout (CLI: -o /path/outside/repo/profile.tar.gz).")
_NO_NAME = ("Cannot determine profile name from archive. Specify it explicitly: hermes profile import <archive> "
            "--name <name>")
_IMPORT_AS_DEFAULT = ("Cannot import as 'default' — that is the built-in root profile (~/.hermes). Specify a "
                      "different name: hermes profile import <archive> --name <name>")


# --- export ------------------------------------------------------------------------------------


def _export_source(store: homes.ProfileStore, profile: homes.ProfileId) -> Path:
    """The directory to export: any directory under the name, even a half-deleted one (its files
    are still worth carrying away)."""
    source = store.root if profile.is_default else store.profiles_dir / profile.name
    if not source.is_dir():
        raise FileNotFoundError(names.unknown(profile))
    return source


def managed_output(root: Path, profile: homes.ProfileId, environ: Mapping[str, str]) -> Path:
    """`<dir>/<name>-<stamp>.tar.gz` in a directory this user owns, outside every Git checkout (an
    archive left in a source tree gets committed)."""
    folder = _export_dir(root, environ)
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError(f"Export directory {folder} is a symlink; refusing to write a profile archive through it. "
                         "Provide an explicit output path.")
    if hasattr(os, "getuid") and folder.stat().st_uid != os.getuid():
        raise ValueError(f"Export directory {folder} is owned by another user; refusing to write a profile archive "
                         "there. Provide an explicit output path.")
    return folder / f"{profile}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"


def _export_dir(root: Path, environ: Mapping[str, str]) -> Path:
    preferred = root / _EXPORT_DIR
    if not _in_checkout(preferred):
        return preferred
    account = Path(paths.user_home(environ) or os.path.expanduser("~"))
    uid = f"-{os.getuid()}" if hasattr(os, "getuid") else ""  # a fixed shared /tmp name is another user's to take
    shared = Path(tempfile.gettempdir()) / f"hermes-profile-exports{uid}"
    for candidate in (account / ".hermes-profile-exports", shared):
        if not _in_checkout(candidate):
            return candidate
    raise ValueError(_NO_SAFE_DESTINATION)


def _in_checkout(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return True  # cannot tell: treat as unsafe
    return any((folder / ".git").exists() for folder in (resolved, *resolved.parents))


def export_profile(store: homes.ProfileStore, profile: homes.ProfileId, destination: str, *,
                   desktop: str | None = None) -> str:
    """Write to the exact path chosen by the caller. Desktop may include its appearance settings."""
    source = _export_source(store, profile)
    with tempfile.TemporaryDirectory() as scratch:
        staged = Path(scratch) / profile.name
        skip = _default_skip(source) if profile.is_default else _named_skip(source)
        shutil.copytree(source, staged, symlinks=True, ignore=skip)
        if desktop is not None:
            overlay = staged / "desktop.json"
            # A previous export may itself have been imported. Never follow a staged symlink.
            overlay.unlink(missing_ok=True)
            overlay.write_text(desktop, encoding="utf-8")
        _scrub(staged, Redactor())
        return _pack(destination, staged, source)


def _uncopyable(directory: str | os.PathLike[str], entries: list[str]) -> set[str]:
    """Caches, sockets and temp files by name, and anything that is not a file, directory or link
    (a FIFO or device would abort the copy)."""
    skipped = set()
    for entry in entries:
        if private.shared_login(entry) or entry == "__pycache__" or entry.endswith(_UNCOPYABLE_SUFFIXES):
            skipped.add(entry)
            continue
        try:
            mode = os.lstat(os.path.join(directory, entry)).st_mode
        except OSError:
            skipped.add(entry)
            continue
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            skipped.add(entry)
    return skipped


def _credentials_anywhere(directory: str | os.PathLike[str], entries: list[str]) -> set[str]:
    where = Path(directory).parts
    return {entry for entry in entries for store in _ANYWHERE
            if entry == store[-1] and where[len(where) + 1 - len(store):] == store[:-1]}


def _is_private(parts: tuple[str, ...]) -> bool:
    folded = tuple(part.casefold() for part in parts)
    if len(folded) == 1 and _STORE_COPY.fullmatch(folded[0]):
        return True
    return any(folded[:len(store)] == store for store in _PRIVATE)


def _named_skip(home: Path) -> Callable[[str, list[str]], set[str]]:
    def skip(directory: str | os.PathLike[str], entries: list[str]) -> set[str]:
        skipped = _uncopyable(directory, entries) | _credentials_anywhere(directory, entries)
        skipped.update(private.runtime(home, Path(directory), entries))
        where = Path(directory).relative_to(home).parts
        skipped.update(entry for entry in entries if _is_private((*where, entry)))
        if Path(directory) == home:
            skipped.update(_RUNTIME_ROOT.intersection(entries))
        return skipped

    return skip


def _default_skip(root: Path) -> Callable[[str, list[str]], set[str]]:
    def skip(directory: str | os.PathLike[str], entries: list[str]) -> set[str]:
        skipped = _uncopyable(directory, entries) | _credentials_anywhere(directory, entries)
        skipped.update(_NPM_FILES.intersection(entries))
        if Path(directory) == root:
            skipped.update(entry for entry in entries if entry not in _DEFAULT_ROOT_KEEP)
        return skipped

    return skip


def _scrub(staged: Path, redactor: Redactor) -> None:
    """Mask secret-shaped text in the staged copy. A link whose target's text changes is replaced
    by the masked text, so the masking never writes back through it into the live home."""
    forced = Mode(force=True)
    for folder, _dirs, files in os.walk(staged):
        for name in files:
            path = Path(folder) / name
            if not _scrubbable(name) or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8-sig")
            except (UnicodeDecodeError, OSError):
                continue
            masked = str(redactor.redact(_mask_envelopes(text), forced))
            if masked == text:
                continue
            if path.is_symlink():
                path.unlink()
            path.write_text(masked, encoding="utf-8")


def _scrubbable(name: str) -> bool:
    lowered = name.lower()
    return (name == ".cursorrules" or lowered.endswith(".env.example") or lowered.startswith("config.yaml.")
            or PurePosixPath(lowered).suffix in _SCRUB_SUFFIXES)


def _mask_envelopes(text: str) -> str:
    """Secrets stored as `{"encoding": ..., "value": ...}` carry no secret-sounding key, so a text
    redactor cannot see them: a JSON document has each such value masked structurally."""
    try:
        document = json.loads(text)
    except ValueError:
        return text
    masked = _masked(document)
    return text if masked == document else json.dumps(masked, indent=2)


def _masked(node: object) -> object:
    if isinstance(node, list):
        return [_masked(item) for item in node]
    if not isinstance(node, dict):
        return node
    if set(node) == {"encoding", "value"} and isinstance(node["value"], str) and node["value"]:
        return {"encoding": node["encoding"], "value": "***"}
    return {key: _masked(value) for key, value in node.items()}


def _pack(archive: str, staged: Path, source: Path) -> str:
    """Write *staged* as `archive` (GNU tar, gzip) through a temp file renamed into place, so a crash
    never leaves a truncated archive under the final name."""
    top, real_source = staged.name, os.path.realpath(source)

    def relink(member: tarfile.TarInfo) -> tarfile.TarInfo:
        # An absolute link into the home (installers make them) becomes relative: import refuses absolute links.
        if member.issym() and os.path.isabs(member.linkname):
            real = os.path.realpath(member.linkname)
            if real == real_source or real.startswith(real_source + os.sep):
                inside = posixpath.join(top, *Path(os.path.relpath(real, real_source)).parts)
                member.linkname = posixpath.relpath(inside, posixpath.dirname(member.name))
        return member

    handle, temp = tempfile.mkstemp(dir=os.path.dirname(archive) or ".", prefix=".archive_", suffix=".tar.gz.tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            with tarfile.open(fileobj=out, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
                tar.add(staged, arcname=top, filter=relink)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, archive)
    except BaseException:
        with suppress(OSError):
            os.unlink(temp)
        raise
    with suppress(OSError):
        fs.fsync_dir(os.path.dirname(os.path.abspath(archive)))
    return archive


# --- import ------------------------------------------------------------------------------------


class NameRequired(ValueError):
    """Import can proceed if the user chooses another profile name."""


def import_profile(home: homes.Home, archive: Path, environ: Mapping[str, str], *,
                   name: str | None = None) -> homes.Home:
    """Publish a new profile only after all archive members and permissions are settled."""
    if not archive.exists():
        raise FileNotFoundError(f"Archive not found: {archive}")
    roots = _archive_roots(archive)
    root = next(iter(roots)) if len(roots) == 1 else None
    wanted = name or root
    if not wanted:
        raise ValueError(_NO_NAME)
    if root is None:
        raise ValueError("Profile archive must contain exactly one top-level directory.")
    profile = names.parse(wanted)
    if profile.is_default:
        raise NameRequired(_IMPORT_AS_DEFAULT)
    store = home.store
    if (store.profiles_dir / profile.name).exists():
        raise FileExistsError(names.half_deleted(store, profile) or _taken(profile))
    store.profiles_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{profile}.staging-", dir=store.profiles_dir,
                                     ignore_cleanup_errors=True) as scratch:
        _extract(archive, Path(scratch))
        tree = Path(scratch) / root
        if not tree.is_dir():
            raise ValueError(f"Profile archive root is missing or invalid: {root}")
        _settle(tree, keep_modes=_keeps_modes(home, environ))
        return store.create(profile, lambda staging: _move(tree, staging))


def _taken(profile: homes.ProfileId) -> str:
    return (f"A profile named '{profile}' already exists. Switch to it with `hermes profile use {profile}`, see all "
            "profiles with `hermes profile list`, or choose a different name.")


def _move(tree: Path, staging: Path) -> None:
    staging.rmdir()
    tree.rename(staging)


def _member_parts(name: str) -> tuple[str, ...]:
    """A member name as path parts below the destination; `ValueError` for an absolute path (POSIX or
    Windows), an empty name or any `..`. Backslashes count as separators."""
    slashed = name.replace("\\", "/")
    posix, windows = PurePosixPath(slashed), PureWindowsPath(name)
    parts = tuple(part for part in posix.parts if part not in ("", "."))
    if not parts or ".." in parts or posix.is_absolute() or windows.is_absolute() or windows.drive:
        raise ValueError(f"Unsafe archive member path: {name}")
    if os.name == "nt" and any(PureWindowsPath(p).drive or PureWindowsPath(p).root for p in parts):
        raise ValueError(f"Unsafe archive member path: {name}")
    return parts


def _archive_roots(archive: Path) -> set[str]:
    """The archive's top-level directories, read before anything is written (every name is checked)."""
    with tarfile.open(archive, "r:gz") as tar:
        return {parts[0] for member in tar.getmembers() for parts in (_member_parts(member.name),)
                if len(parts) > 1 or member.isdir()}


_Link = tuple[tarfile.TarInfo, Path, Path]  # member, where it goes, its top-level directory


def _extract(archive: Path, destination: Path) -> None:
    """Directories and regular files as they are; symlinks last (no file is written through one) and
    only when they resolve inside their top-level directory; any other member refuses the archive."""
    links: list[_Link] = []
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            parts = _member_parts(member.name)
            target = destination.joinpath(*parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.issym():
                links.append((member, target, destination / parts[0]))
            elif member.isfile():
                _write_member(tar, member, target)
            else:
                raise ValueError(f"Unsupported archive member type: {member.name}")
    _place_links(links)


def _write_member(tar: tarfile.TarFile, member: tarfile.TarInfo, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    data = tar.extractfile(member)
    if data is None:
        raise ValueError(f"Cannot read archive member: {member.name}")
    with data, open(target, "wb") as out:
        shutil.copyfileobj(data, out)
    with suppress(OSError):
        os.chmod(target, member.mode & 0o777)


def _place_links(links: list[_Link]) -> None:
    for member, target, top in links:
        through_link = any((top / parent).is_symlink() for parent in target.relative_to(top).parents)
        if (PurePosixPath(member.linkname.replace("\\", "/")).is_absolute() or PureWindowsPath(member.linkname).drive
                or through_link):
            raise ValueError(f"Archive symlink escapes the destination: {member.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(target):
            raise ValueError(f"Archive symlink collides with another member: {member.name}")
        text = member.linkname.replace("\\", "/").replace("/", os.sep)
        try:
            os.symlink(text, target, target_is_directory=os.path.isdir(target.parent / text))
        except OSError as error:  # Windows without the symlink privilege
            raise ValueError(f"Cannot create the archive symlink {member.name} on this system: {error}") from error
    # Judged once every link exists (`y/../..` escapes only through `y`), with the top directory under a
    # random name: it is published under another name, so `../<top>/x` must not count as inside.
    for top in {top for _member, _target, top in links}:
        moved = top.with_name(f".{uuid.uuid4().hex}")
        top.rename(moved)
        try:
            real_top = os.path.realpath(moved)
            for member, target, _top in (link for link in links if link[2] == top):
                real = os.path.realpath(moved / target.relative_to(top))
                if real != real_top and not real.startswith(real_top + os.sep):
                    raise ValueError(f"Archive symlink escapes the destination: {member.name}")
        finally:
            moved.rename(top)


def _settle(tree: Path, *, keep_modes: bool) -> None:
    """Make the extracted tree this machine's: no foreign managed runtimes, no world access to
    config.yaml, and `.env` a real owner-only file."""
    # Older archives can contain the exporting gateway's credentials.
    def unreadable(error: OSError) -> None:
        raise error

    for folder, dirs, files in os.walk(tree, onerror=unreadable):
        directory = Path(folder)
        entries = dirs + files
        skip = private.runtime(tree, directory, entries)
        skip.update(name for name in entries if private.shared_login(name))
        if directory == tree:
            skip.update(_RUNTIME_ROOT.intersection(entries))
        dirs[:] = [d for d in dirs if d not in skip]
        for name in skip:
            child = directory / name
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    _repair_redacted_config(tree / "config.yaml")
    if not keep_modes:
        with suppress(OSError):
            mode = (tree / "config.yaml").stat().st_mode & 0o7777
            if mode & 0o007:
                os.chmod(tree / "config.yaml", mode & ~0o007)
    env = tree / ".env"
    if env.is_symlink():  # only in-tree links survive extraction; the copy gets its own mode
        handle, temp = tempfile.mkstemp(dir=tree, prefix=".env.")
        with os.fdopen(handle, "wb") as out:
            if env.is_file():
                with open(env, "rb") as data:
                    shutil.copyfileobj(data, out)
        os.replace(temp, env)
    if env.is_file():
        os.chmod(env, 0o600)


def _repair_redacted_config(path: Path) -> None:
    """An unquoted credential masked as `***` by the exporter is an undefined YAML alias.

    Only repair an otherwise valid document in staging. The scanner distinguishes the
    exporter's bare placeholders from comments, block text, quoted strings and real aliases.
    Leave malformed documents untouched for config recovery. A removed key must not become
    a literal credential on the destination machine.
    """
    if path.is_symlink() or not path.is_file():
        return
    try:
        original = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return
    if "***" not in original:
        return
    with suppress(yaml.YamlError):
        yaml.parse(original)
        return
    parts: list[str] = []
    after_colon = False
    start = 0
    try:
        for token in YAML(typ="safe", pure=True).scan(original):
            if after_colon and isinstance(token, AliasToken) and token.value == "**":
                parts.extend((original[start:token.start_mark.index], "''"))
                start = token.end_mark.index
            after_colon = isinstance(token, ValueToken)
        if not parts:
            return
        repaired = "".join((*parts, original[start:]))
        yaml.parse(repaired)
    except (YAMLError, yaml.YamlError):
        return
    fs.atomic_write(path, repaired)


def _keeps_modes(home: homes.Home, environ: Mapping[str, str]) -> bool:
    """Managed installs and containers keep their deliberate file modes."""
    if platform.managed_system(home, environ) is not None:
        return True
    if environ.get("HERMES_CONTAINER") or environ.get("HERMES_SKIP_CHMOD"):
        return True
    return platform.container_in(environ)
