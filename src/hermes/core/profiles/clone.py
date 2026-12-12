"""A new profile from an existing home: data in (`CloneRequest`), files out (a staging directory
that `ProfileStore.create` publishes with one rename).

`CloneMode.CLONE` takes the source's config.yaml, `.env`, SOUL.md, skills, plugins and its memory files;
`CloneMode.CLONE_ALL` takes the whole home except its history (sessions, `state.db`, checkpoints,
backups, cron jobs) and, from the default home, the installation around it. Either leaves the
source's messaging channels behind unless `keep_channels`: bot keys and allowlists in `.env`,
platform sections in config.yaml, and (`CLONE_ALL`) the bots' runtime state, because two gateways on
one bot token fight over it. A `CLONE` config is migrated to the current schema; a `CLONE_ALL` copy
stays as it was.

`prepare` reads the source and checks which forms this build can clone. Logins are always
handled by the caller's credential filter. Even a full clone does not stage unfiltered grants.
`build` checks the identity of the source homes again before publishing the result.
"""

import enum
import ntpath
import os
import re
import shutil
import stat
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from hermes.core import liveness
from hermes.core.config import layers, migrations, schema, yaml
from hermes.core.config.env import EnvFile
from hermes.core.fs import FileLock, LockTimeout, write_secret
from hermes.core.home import Home, ProfileState, initialize
from hermes.core.profiles import channels, private
from hermes.core.profiles.channels import Tree
from hermes.core.profiles.ownership import FOLDER, Marker, marker

# What a created profile starts with, fresh or cloned: these folders, made at the umask ...
PROFILE_DIRS = ("memories", "sessions", "skills", "skins", "logs", "plans", "workspace", "cron", "home")
# ... and, when it has no keys of its own, this `.env`.
PLACEHOLDER_ENV = ("# Per-profile secrets for this Hermes profile.\n"
                   "# API keys and tokens set here override the shell environment.\n"
                   "# Behavioral settings belong in config.yaml, not here.\n")

# Never copied by CLONE_ALL, from any source: history, and state bound to the source (its cron
# jobs would run twice, its sign-ins and migrations are its own).
_HISTORY = frozenset({"state.db", "state.db-wal", "state.db-shm", "sessions", "backups", "state-snapshots",
                      "checkpoints", "cron", "webapp", "backend_migration", "backend_migration.json"})
# ... and from the default home only: the installation and what lives beside the profile.
_INSTALL = frozenset({"hermes-agent", ".worktrees", "profiles", "bin", "node_modules", ".hermes-runtime", "node",
                      "models", "runtimes", "portal-recovery", "lost+found", FOLDER})
_GATEWAY_STORES = re.compile(r"gateway-connections?(?:-tokens)?\.json(?:\..+)?")
_LOGIN_STORES = re.compile(r"(?:auth|\.anthropic_oauth)\.json(?:\..+)?")
_UNCOPYABLE_SUFFIXES = (".sock", ".tmp", ".pyc", ".pyo")
_CORE_MEMORY = frozenset({"", "builtin", "built-in", "core", "default", "local", "none"})


# A hand-edited memory.provider is a name, not authority to copy other home or application data.
_RESERVED_MEMORY = frozenset(PROFILE_DIRS) | _CORE_MEMORY | _INSTALL | _HISTORY | {
    "a2a_conversations", "attachments", "audio_cache", "cache", "channel_directory", "config", "desktop",
    "discord_threads", "facts", "gateway_voice_mode", "google_chat_bot_id", "google_chat_thread_counts",
    "import-sync", "installs", "kanban", "knowledge", "locks", "matrix_threads", "modal_snapshots",
    "models_dev_cache", "package", "package-lock", "pastes", "pending", "pets", "platforms", "plugins",
    "preferences", "profile", "sandboxes", "scripts", "shell-hooks-allowlist",
    "skill-bundles", "slack-manifest", "state", "tmp", "todo", "tools", "ui-preferences",
    "vercel_sandbox_snapshots",
}


class CloneMode(enum.Enum):
    CLONE = "clone"  # the identity: config, keys, SOUL.md, skills, memories
    CLONE_ALL = "clone-all"  # the whole home but its history


class Refusal(enum.Enum):
    """Why a clone is refused, before anything is written."""

    SOURCE_MISSING = "the source home does not exist"
    SOURCE_CHANGED = "the source profile changed during creation"
    UNREADABLE_CONFIG = "a config.yaml this build cannot read"
    SOURCE_LOGINS = "logins and vaults of the source"  # CLONE_ALL
    PLUGIN_PATH = "unsafe plugins directory or installer lock"
    COPIES_LOGINS = "copying logins"
    NEEDS_EFFECTS = "a config.yaml that needs more than a migration"  # CLONE


class CloneRefused(Exception):
    """A clone this build will not make; *reason* is for the caller to word, *source* the home asked for."""

    def __init__(self, reason: Refusal, source: Path) -> None:
        super().__init__(f"{reason.value}: {source}")
        self.reason, self.source = reason, source


@dataclass(frozen=True, slots=True, kw_only=True)
class CloneRequest:
    source: Home  # the home cloned from
    launch: Home  # the profile the caller runs as: an empty clone takes its keys
    mode: CloneMode = CloneMode.CLONE
    keep_channels: bool = False  # copy bot tokens, allowlists and platform sections too
    isolated_auth: bool = False  # copy even when the default profile is the source
    recover_incomplete: bool = False  # CLI recovery of a profile left by an interrupted delete
    copy_logins: Callable[[Path, Path], None] | None = None  # provisioner strips rotating tokens
    sync_imports: bool = False  # carry `import-sync.json` (CLONE)
    soul: str  # SOUL.md for a clone whose source has none, and in place of a seeded one
    seeded_souls: frozenset[str] = frozenset()  # SOUL.md texts Hermes wrote and the user never changed


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    """Backend handoff and directory replacement both invalidate staged credentials."""

    device: int
    inode: int
    owner: Marker | None


@dataclass(frozen=True, slots=True)
class Prepared:
    """A request whose source was read and every refusal decided; `build` only writes."""

    request: CloneRequest
    config: Tree  # the source's config.yaml ({} when absent)
    env: bytes  # the source's `.env` (b"" when absent)
    running: frozenset[str]  # the shared-prefix platforms the source runs
    launch_config: Tree
    source_state: ProfileState
    source_identity: SourceIdentity
    launch_identity: SourceIdentity

    def check_source(self) -> None:
        """The same directory names must still refer to the homes that supplied the settings."""
        request = self.request
        current = source_identity(request.source, expected=self.source_state)
        if current != self.source_identity:
            raise CloneRefused(Refusal.SOURCE_CHANGED, request.source.path)
        if request.launch != request.source and source_identity(request.launch) != self.launch_identity:
            raise CloneRefused(Refusal.SOURCE_CHANGED, request.launch.path)

    def channels_left(self) -> list[str]:
        """The platforms whose settings the clone leaves behind, sorted; [] when they are kept."""
        if self.request.keep_channels:
            return []
        return channels.configured(self.config, self.env, self.running)


def _voice(launch: Tree, *, new_file: bool) -> dict[str, object]:
    """Keep raw ${KEY} references and leave wake-word enrollment with its profile.
    The original writer omits pins equal to defaults when merging into an existing file."""
    voice = {key: launch[key] for key in ("stt", "tts", "voice") if launch.get(key)}
    return voice if new_file or not voice else layers.rebase(schema.defaults(), voice, {})


def seed_sections(launch: Tree) -> dict[str, object]:
    """A fresh profile's explicit model and speech choices."""
    model = launch.get("model")
    return {**({"model": model} if model else {}), **_voice(launch, new_file=not model)}


def source_identity(home: Home, *, expected: ProfileState = ProfileState.LIVE) -> SourceIdentity:
    try:
        info = home.path.stat()
        if stat.S_ISDIR(info.st_mode) and not liveness.changing(home) and home.store.state(home.profile) is expected:
            return SourceIdentity(info.st_dev, info.st_ino, marker(home))
    except OSError:
        pass
    raise CloneRefused(Refusal.SOURCE_CHANGED, home.path)


def prepare(request: CloneRequest, environ: Mapping[str, str] | None = None) -> Prepared:
    """Read the source and refuse, before anything is written, what this build cannot clone."""
    source = request.source.path
    if not _same(source, request.launch.path) and not source.is_dir():
        raise CloneRefused(Refusal.SOURCE_MISSING, source)
    state = ProfileState.LIVE
    if (request.recover_incomplete
            and request.source.store.state(request.source.profile) is ProfileState.DELETE_INCOMPLETE):
        state = ProfileState.DELETE_INCOMPLETE
    identity = source_identity(request.source, expected=state)
    launch_identity = identity if request.launch == request.source else source_identity(request.launch)
    env = _read(source / ".env")
    config = _tree(source / "config.yaml")
    launch = config if _same(request.launch.path, source) else _tree(
        request.launch.path / "config.yaml", optional=True)
    values = channels.values(env, source, request.launch.path, environ or {})
    prepared = Prepared(request, config, env, channels.running(config, values), launch,
                        state, identity, launch_identity)
    reason = _refusal(prepared)
    if reason is not None:
        raise CloneRefused(reason, source)
    return prepared


def _refusal(prepared: Prepared) -> Refusal | None:
    request, source = prepared.request, prepared.request.source.path
    root = request.launch.root
    if request.mode is CloneMode.CLONE_ALL:
        if os.path.lexists(source / "vault"):
            return Refusal.SOURCE_LOGINS
        if request.copy_logins is None and any(os.path.lexists(source / held)
                                               for held in ("auth.json", ".anthropic_oauth.json")):
            return Refusal.SOURCE_LOGINS
    auth_home = source if (source / "auth.json").exists() else root
    shared = not request.isolated_auth and _same(auth_home, root)
    if not shared and (auth_home / "auth.json").is_file() and request.copy_logins is None:
        return Refusal.COPIES_LOGINS
    _configured(prepared, _read(source / "config.yaml").decode("utf-8", errors="replace"), dry_run=True)
    return None


# --- the build ---------------------------------------------------------------------------------------


def build(staging: Path, prepared: Prepared, *, comments: Callable[[], str] | None = None) -> bool:
    """Fill *staging* with the clone. True when its `.env` took the launch profile's keys."""
    prepared.check_source()
    request, source = prepared.request, prepared.request.source.path
    whole = request.mode is CloneMode.CLONE_ALL
    with _stable_plugins(source):
        if whole:
            _copy_everything(source, staging, is_root=_same(source, request.launch.root))
        else:
            _copy_identity(source, staging, sync_imports=request.sync_imports)
            provider = memory_provider(prepared.config)
            if provider != memory_provider(_tree(staging / "config.yaml")):
                raise CloneRefused(Refusal.SOURCE_CHANGED, source)
            if provider:
                _copy_memory(source, staging, provider)
    if not request.keep_channels:
        _write_if_changed(staging / ".env", channels.strip_env(_read(staging / ".env"), prepared.running))
        if whole:
            for entry in channels.state_entries(staging):
                _remove(entry)
    _finish(staging, prepared, comments)
    if request.copy_logins is not None:
        own_store = whole and os.path.lexists(source / "auth.json")
        copy_accounts(request.source, staging, request.copy_logins, isolated=request.isolated_auth or own_store)
    copied = mirror_launch_env(staging, request.launch, keep_channels=request.keep_channels)
    prepared.check_source()
    return copied


@contextmanager
def _stable_plugins(source: Path) -> Generator[None]:
    """Copy an installed revision with its matching provenance, without creating a source lock file."""
    # Install, update and remove lock beside plugins/ before changing the tree or its records.
    plugins = source / "plugins"
    if plugins.is_symlink() or plugins.is_junction():
        raise CloneRefused(Refusal.PLUGIN_PATH, source)
    lock = FileLock.beside(plugins, timeout=0)
    try:
        info = os.lstat(lock.path)
    except FileNotFoundError:
        present = False
    else:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise CloneRefused(Refusal.PLUGIN_PATH, source)
        present = True
    try:
        with lock if present else nullcontext():
            yield
            # The first installer created this persistent file while we were copying.
            if not present and os.path.lexists(lock.path):
                raise CloneRefused(Refusal.SOURCE_CHANGED, source)
    except LockTimeout:
        raise CloneRefused(Refusal.SOURCE_CHANGED, source) from None


def _plugin_staging(parent: Path, entries: list[str]) -> set[str]:
    # .install-metadata.json is the provenance record, not an in-flight installation.
    return {name for name in entries if name.startswith((".install-", ".update-", ".remove-"))
            and (parent / name).is_dir()}


def _copy_identity(source: Path, staging: Path, *, sync_imports: bool) -> None:
    for part in PROFILE_DIRS:
        (staging / part).mkdir(parents=True, exist_ok=True)
    for relative in ("config.yaml", ".env", "SOUL.md"):
        _copy_file(source, staging, relative)
    if (source / "skills").is_dir():
        shutil.copytree(source / "skills", staging / "skills", symlinks=True, ignore=_uncopyable, dirs_exist_ok=True)
    plugins = source / "plugins"
    if plugins.is_dir():
        def skip(parent: str, entries: list[str]) -> set[str]:
            skipped = _uncopyable(parent, entries)
            if Path(parent) == plugins:
                skipped.update(_plugin_staging(plugins, entries))
            return skipped

        shutil.copytree(plugins, staging / "plugins", symlinks=True, ignore=skip)
    for relative in ("memories/MEMORY.md", "memories/USER.md", *(("import-sync.json",) if sync_imports else ())):
        _copy_file(source, staging, relative)


def memory_provider(config: Tree) -> str | None:
    """The selected external provider owns <name>/ and <name>.json, never another home store."""
    memory = config.get("memory")
    provider = memory.get("provider") if isinstance(memory, dict) else None
    name = provider.strip() if isinstance(provider, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", name) or name.endswith(".") or ntpath.isreserved(name):
        return None
    key = name.casefold()
    if (key in _RESERVED_MEMORY or private.reserved_memory_path(key)
            or _GATEWAY_STORES.fullmatch(f"{key}.json")):
        return None
    return name


def _copy_memory(source: Path, staging: Path, name: str) -> None:
    """Copy only the active provider's own settings. Never execute a provider or follow a link."""
    def copy(path: Path, target: Path, *, root: bool = False) -> None:
        info = path.lstat()
        if path.is_junction() or private.shared_login(path.name):
            return
        if stat.S_ISDIR(info.st_mode) and (not root or path.name == name):
            target.mkdir(mode=0o700)
            for item in path.iterdir():
                copy(item, target / item.name)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and (not root or path.name != name):
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as src:
                if not os.path.samestat(info, os.fstat(src.fileno())):
                    raise CloneRefused(Refusal.SOURCE_CHANGED, source)
                with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as dst:
                    shutil.copyfileobj(src, dst)

    for entry in (name, f"{name}.json"):
        if os.path.lexists(source / entry):
            copy(source / entry, staging / entry, root=True)


def _copy_file(source: Path, staging: Path, relative: str) -> None:
    if not (source / relative).exists():
        return
    (staging / relative).parent.mkdir(parents=True, exist_ok=True)
    if relative == ".env":
        if not (source / relative).is_file():
            raise ValueError("Expected a regular .env file.")
        write_secret(staging / relative, (source / relative).read_bytes())
    else:
        shutil.copy2(source / relative, staging / relative)


def _copy_everything(source: Path, staging: Path, *, is_root: bool) -> None:
    shutil.copytree(source, staging, symlinks=True, ignore=_whole_home_skip(source, is_root), dirs_exist_ok=True)
    _copy_file(source, staging, ".env")
    for name in ("config.yaml", "SOUL.md"):  # edited below: never through a link
        path = staging / name
        if path.is_symlink():
            target = Path(os.path.realpath(source / name))
            path.unlink()
            if target.is_file():
                shutil.copy2(target, path)
    for part in PROFILE_DIRS:  # the history folders left out still exist, empty, so the clone runs
        (staging / part).mkdir(parents=True, exist_ok=True)


def _whole_home_skip(source: Path, is_root: bool) -> Callable[[str, list[str]], set[str]]:
    excluded = _HISTORY | (_INSTALL if is_root else frozenset())

    def skip(parent: str, entries: list[str]) -> set[str]:
        skipped = _uncopyable(parent, entries)
        # Filter as copytree walks the source. Unlinking nested paths afterwards
        # could follow a copied directory link and delete the original's files.
        skipped.update(private.runtime(source, Path(parent), entries))
        if Path(parent) == source / "plugins":
            skipped.update(_plugin_staging(Path(parent), entries))
        # A raw copy, even temporarily, could expose a rotating token before filtering or
        # inherit a permissive source mode. Only the credential writer creates auth.json.
        if Path(parent) == source:
            for entry in entries:
                name = entry.casefold()
                if (name in excluded or name in (".env", "plugins.lock") or _LOGIN_STORES.fullmatch(name)
                        or _GATEWAY_STORES.fullmatch(name)):
                    skipped.add(entry)
        return skipped

    return skip


def _uncopyable(parent: str, entries: list[str]) -> set[str]:
    """Caches, sockets and temp files by name, and anything that is not a file, folder or link.
    (`shutil.copytree`'s `ignore` signature: *parent* is the folder holding *entries*.)"""
    skipped = set()
    for entry in entries:
        try:
            mode = os.lstat(os.path.join(parent, entry)).st_mode
        except OSError:
            skipped.add(entry)
            continue
        if private.shared_login(entry) or entry == "__pycache__" or entry.endswith(_UNCOPYABLE_SUFFIXES) or not (
                stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            skipped.add(entry)
    return skipped


def _remove(entry: Path) -> None:
    if entry.is_symlink() or not entry.is_dir():
        entry.unlink(missing_ok=True)
    else:
        shutil.rmtree(entry, ignore_errors=True)


def _finish(staging: Path, prepared: Prepared, comments: Callable[[], str] | None) -> None:
    request = prepared.request
    if not os.path.lexists(staging / ".env"):
        _write_private(staging / ".env", PLACEHOLDER_ENV.encode("utf-8"))
    config = staging / "config.yaml"
    if config.is_file() or _voice(prepared.launch_config, new_file=True):
        current = _read(config).decode("utf-8", errors="replace")
        text, _, migrated = _configured(prepared, current)
        if migrated and not current.strip() and comments is not None:
            doc = yaml.Document(text)
            doc.append_comments(comments())
            text = doc.text
        if not config.is_file():
            _write_private(config, text.encode("utf-8"))
        else:
            _write_if_changed(config, text.encode("utf-8"))
        # The old migration wrote it owner-only; its other edits kept the mode. No access for others either way.
        os.chmod(config, (0o600 if migrated else stat.S_IMODE(config.stat().st_mode)) & ~0o007)
    if not os.path.lexists(staging / "SOUL.md"):
        (staging / "SOUL.md").write_text(request.soul, encoding="utf-8")
    if request.mode is CloneMode.CLONE:  # the old --clone reached the home skeleton reading what it copied
        initialize(staging, request.soul, seeded=request.seeded_souls)


def _configured(prepared: Prepared, current: str, *, dry_run: bool = False) -> tuple[str, Tree, bool]:
    """The clone's config.yaml text and data, and whether a migration changed it: *current* with the
    multiplexer's flag (CLONE) and the channels (unless kept) taken out, no per-install update
    channels, and (CLONE) migrated to the current schema."""
    request = prepared.request
    try:
        doc = yaml.Document(current)
    except yaml.YamlError:
        raise CloneRefused(Refusal.UNREADABLE_CONFIG, request.source.path) from None
    if request.mode is CloneMode.CLONE:
        _drop(doc, [("multiplex_profiles",), ("gateway", "multiplex_profiles")])
    if not request.keep_channels:
        _drop(doc, channels.config_paths(doc.data))
    update = doc.data.get("update")
    if isinstance(update, dict) and "installs" in update:
        doc.delete(("update", "installs")) if len(update) > 1 else doc.delete(("update",))
    if request.mode is CloneMode.CLONE and not doc.data:
        # An existing empty file gets a fresh version stamp. A missing file stays absent.
        doc = yaml.Document("")
    migrated = request.mode is CloneMode.CLONE and _migrate(doc, current, prepared, dry_run=dry_run)
    # Preserve the source's choices, including an explicit empty section.
    for key, value in _voice(prepared.launch_config, new_file=not current).items():
        if key not in doc.data:
            doc.set((key,), value)
            migrated = True
    if doc.text == current:
        return current, doc.data, migrated
    # The old writers wrote what they changed as plain UTF-8 with LF line ends.
    return doc.text.removeprefix("﻿").replace("\r\n", "\n"), doc.data, migrated


def _drop(doc: yaml.Document, paths: list[tuple[str, ...]]) -> None:
    """Delete *paths*; a `gateway` section left empty goes too."""
    had_gateway = isinstance(doc.data.get("gateway"), dict)
    for path in paths:
        doc.delete(path)
    if had_gateway and doc.data.get("gateway") == {} and any(p[0] == "gateway" for p in paths):
        doc.delete(("gateway",))


def _migrate(doc: yaml.Document, text: str, prepared: Prepared, *, dry_run: bool) -> bool:
    """Migrate *doc* in place; whether the migration wrote."""
    migrated = migrations.migrate(doc.data, migrations.Context(defaults=schema.defaults(), home_label="",
                                                               config_text=text))
    if migrated.effects or (migrated.refusal and dry_run):
        raise CloneRefused(Refusal.NEEDS_EFFECTS, prepared.request.source.path)
    if migrated.changed:
        doc.replace(migrated.doc)
    return migrated.changed


def copy_accounts(source: Home, staging: Path, copy_logins: Callable[[Path, Path], None], *, isolated: bool) -> None:
    """A named source's own logins go with its keys. A source without its own
    store uses the root, shared by default. Never substitute a different launch profile."""
    if not source.path.is_dir():
        raise FileNotFoundError(source.path)
    local = source.path / "auth.json"
    auth = local if os.path.lexists(local) else source.root / "auth.json"
    if os.path.lexists(auth) and (isolated or not _same(auth.parent, source.root)):
        copy_logins(auth, staging)


def mirror_launch_env(staging: Path, home: Home, *, keep_channels: bool = False) -> bool:
    """A clone whose `.env` assigns nothing takes the launch profile's keys (its bots left out)."""
    if marker(home):
        return False
    launch = _read(home.path / ".env")
    mine = EnvFile.parse(_read(staging / ".env")).assignments
    theirs = EnvFile.parse(launch).assignments
    if any(a.value is not None for a in mine) or not any(a.value is not None for a in theirs):
        return False
    _write_private(staging / ".env", launch if keep_channels else channels.strip_env(launch))
    return True


# --- small readers and writers ---------------------------------------------------------------------


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _tree(path: Path, *, optional: bool = False) -> Tree:
    try:
        return yaml.parse(path.read_bytes().decode("utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        if optional:  # An unrelated launcher's unreadable settings supply no defaults.
            return {}
        raise CloneRefused(Refusal.UNREADABLE_CONFIG, path.parent) from None


def _write_private(path: Path, data: bytes) -> None:
    """*data* in *path*, owner-only when it is created (an existing file keeps its mode)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _write_if_changed(path: Path, data: bytes) -> None:
    if path.is_file() and data != path.read_bytes():
        with open(path, "r+b") as handle:  # in place: the file keeps its mode
            handle.write(data)
            handle.truncate()


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
