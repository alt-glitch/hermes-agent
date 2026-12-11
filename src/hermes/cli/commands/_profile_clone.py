"""`hermes profile create NAME --clone | --clone-from SOURCE | --clone-all`: a new profile from an
existing one, built in staging and published with one rename like a fresh one.

`--clone` (and `--clone-from`) takes the source's config.yaml, `.env`, SOUL.md, skills and its two
memory files; `--clone-all` takes the whole home except its history (sessions, `state.db`,
checkpoints, backups, cron jobs) and, from the default home, the installation around it. Either
leaves the source's messaging channels behind unless `--clone-channels`: bot keys and allowlists in
`.env`, platform sections in config.yaml, and (`--clone-all`) the bots' runtime state. A `--clone`
config is migrated to the current schema; a `--clone-all` copy stays as it was.

Everything is read and every refusal decided before anything is written. Forms whose outcome
depends on parts not rebuilt raise `NotBuilt` then: a copy of logins (their single-use grants must
be dropped), a keychain vault, plugins or a memory provider in a `--clone` source, a launch model or
voice settings the clone would inherit, a config the migration cannot settle without effects.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.commands import _profile_channels as channels
from hermes.cli.commands import _profile_names as names
from hermes.cli.context import NotBuilt
from hermes.core import home as homes

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from hermes.cli.context import Context
    from hermes.core.config.yaml import Document

# Never copied by --clone-all, from any source: history, and state bound to the source (its cron
# jobs would run twice, its sign-ins and migrations are its own).
_HISTORY = frozenset({"state.db", "state.db-wal", "state.db-shm", "sessions", "backups", "state-snapshots",
                      "checkpoints", "cron", "webapp", "backend_migration", "backend_migration.json"})
# ... and from the default home only: the installation and what lives beside the profile.
_INSTALL = frozenset({"hermes-agent", ".worktrees", "profiles", "bin", "node_modules", ".hermes-runtime", "node",
                      "models", "runtimes", "portal-recovery", "lost+found"})
_GATEWAY_STORES = re.compile(r"gateway-connections?(?:-tokens)?\.json(?:\..+)?")
# Runtime identity of the source's processes: a clone that kept them could stop the source's.
_RUNTIME = ("gateway.pid", "gateway_state.json", "processes.json", "bot-desktop/launcher.pid", "bot-desktop/env",
            "bot-desktop/rfb.sock", "bot-desktop/lease.json", "bot-desktop/lease.lock",
            "bot-desktop/browser-profile/DevToolsActivePort", "bot-desktop/browser-profile/SingletonLock",
            "bot-desktop/browser-profile/SingletonCookie", "bot-desktop/browser-profile/SingletonSocket")
_UNCOPYABLE_SUFFIXES = (".sock", ".tmp", ".pyc", ".pyo")
_CORE_MEMORY = frozenset({"", "builtin", "built-in", "core", "default", "local", "none"})


@dataclass
class Source:
    """The home cloned from, as the old command named it."""

    path: Path
    label: str  # the name typed after --clone-from, else the launch profile's
    tree: Mapping[str, Any]  # its config.yaml (empty when absent)
    env_raw: bytes  # its .env ("" when absent)
    running: frozenset[str] = frozenset()  # the shared-prefix platforms it runs


def resolve_source(ctx: Context) -> Source:
    """The source home; refused in the old words when it does not exist."""
    raw = ctx.args.clone_from
    if raw is None:
        path, label = ctx.home.path, _launch_label(ctx)
    else:
        try:
            profile = names.parse(raw)
        except homes.InvalidProfileName as refused:
            raise names.Refused(f"Error: {refused}") from None
        path, label = ctx.home.store.home(profile).path, raw
        if not path.is_dir():
            raise names.Refused(f"Error: Source profile '{profile}' does not exist at {path}")
    env_raw = _read(path / ".env")
    tree = _tree(path / "config.yaml")
    return Source(path, label, tree, env_raw, channels.running(tree, _env_values(env_raw)))


def check(ctx: Context, source: Source) -> None:
    """Refuse, before anything is written, what this build cannot clone as the old command did."""
    args, root = ctx.args, ctx.home.root
    what = "hermes profile create --clone-all" if args.clone_all else "hermes profile create --clone"
    for env in (source.env_raw, _read(ctx.home.path / ".env")):  # the launch keys may fill an empty .env
        if any("${" in value for value in _env_values(env).values()):
            raise NotBuilt(f"{what} (a .env value naming another variable)")
    if (source.path / "config.yaml").exists() and not source.tree and _read(source.path / "config.yaml").strip():
        raise NotBuilt(f"{what} (a config.yaml this build cannot read)")
    if args.clone_all:
        for held in ("auth.json", ".anthropic_oauth.json", "vault"):
            if os.path.lexists(source.path / held):
                raise NotBuilt(f"{what} (logins and vaults of the source)")
    else:
        if _has_entries(source.path / "plugins"):
            raise NotBuilt(f"{what} (plugins of the source)")
        memory = source.tree.get("memory")
        provider = memory.get("provider") if isinstance(memory, dict) else None
        if isinstance(provider, str) and provider.strip().lower() not in _CORE_MEMORY:
            raise NotBuilt(f"{what} (a memory provider)")
    auth_home = source.path if (source.path / "auth.json").exists() else root
    shared = not args.isolated_auth and _same(auth_home, root)
    if not shared and (auth_home / "auth.json").is_file():
        raise NotBuilt(f"{what} (copying logins)")
    clone_tree = configured_text(source, ctx, dry_run=True)[1]
    launch_tree = source.tree if _same(ctx.home.path, source.path) else _tree(ctx.home.path / "config.yaml")
    if any(launch_tree.get(k) and k not in clone_tree for k in ("stt", "tts", "voice")):
        raise NotBuilt(f"{what} (voice settings of the launch profile)")
    if _inherits_model(launch_tree.get("model"), clone_tree.get("model")):
        raise NotBuilt(f"{what} (a launch model the clone would inherit)")


def _inherits_model(launch: Any, clone: Any) -> bool:
    """Whether the old command would copy the launch model into the clone (not ported)."""
    if isinstance(clone, str) or (isinstance(clone, dict) and clone.get("provider") and clone.get("default")):
        return False  # its own pin stays (a string the old code crashed on, leaving it as it was)
    if isinstance(launch, dict):
        return bool(launch.get("provider") and launch.get("default"))
    return bool(launch)  # the old loader's view of another shape is not ported: refuse rather than guess


# --- the build ---------------------------------------------------------------------------------------


def build(staging: Path, ctx: Context, source: Source, layout: tuple[str, ...], soul: str) -> bool:
    """Fill *staging* with the clone. True when its `.env` took the launch profile's keys."""
    args = ctx.args
    if args.clone_all:
        _copy_everything(source.path, staging, is_root=_same(source.path, ctx.home.root))
    else:
        _copy_identity(source.path, staging, layout, sync_imports=args.sync_imports)
    if not args.clone_channels:
        _write_if_changed(staging / ".env", channels.strip_env(_read(staging / ".env"), source.running))
        if args.clone_all:
            for entry in channels.state_entries(staging):
                _remove(entry)
    _finish(staging, ctx, source, soul)
    return _mirror_launch_env(staging, ctx)


def _copy_identity(source: Path, staging: Path, layout: tuple[str, ...], *, sync_imports: bool) -> None:
    for part in layout:
        (staging / part).mkdir(parents=True, exist_ok=True)
    for relative in ("config.yaml", ".env", "SOUL.md"):
        _copy_file(source, staging, relative)
    if (source / "skills").is_dir():
        shutil.copytree(source / "skills", staging / "skills", symlinks=True, ignore=_uncopyable, dirs_exist_ok=True)
    for relative in ("memories/MEMORY.md", "memories/USER.md", *(("import-sync.json",) if sync_imports else ())):
        _copy_file(source, staging, relative)


def _copy_file(source: Path, staging: Path, relative: str) -> None:
    if not (source / relative).exists():
        return
    (staging / relative).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / relative, staging / relative)
    if relative == ".env":
        with contextlib.suppress(OSError):
            os.chmod(staging / relative, 0o600)


def _copy_everything(source: Path, staging: Path, *, is_root: bool) -> None:
    from hermes.cli.commands._profile_create import LAYOUT

    shutil.copytree(source, staging, symlinks=True, ignore=_whole_home_skip(source, is_root), dirs_exist_ok=True)
    for name in (".env", "config.yaml", "auth.json", "SOUL.md"):  # edited below: never through a link
        path = staging / name
        if path.is_symlink():
            target = Path(os.path.realpath(source / name))
            path.unlink()
            if target.is_file():
                shutil.copy2(target, path)
    with contextlib.suppress(OSError):
        os.chmod(staging / ".env", 0o600)
    for part in LAYOUT:  # the history folders left out still exist, empty, so the clone runs
        (staging / part).mkdir(parents=True, exist_ok=True)
    for stale in _RUNTIME:
        (staging / stale).unlink(missing_ok=True)


def _whole_home_skip(source: Path, is_root: bool) -> Callable[[str, list[str]], set[str]]:
    top = source.resolve()
    excluded = _HISTORY | (_INSTALL if is_root else frozenset())

    def skip(directory: str, entries: list[str]) -> set[str]:
        skipped = _uncopyable(directory, entries)
        try:
            here = Path(directory).resolve()
        except (OSError, ValueError):
            return skipped  # over-copy rather than drop the user's files
        if "provider-plugins" in entries and here == top / "runtime":
            skipped.add("provider-plugins")  # per-process snapshots, rebuilt from plugins/
        if here == top:
            skipped |= excluded & set(entries)
            skipped |= {e for e in entries if _GATEWAY_STORES.fullmatch(e.casefold())}
        return skipped

    return skip


def _uncopyable(directory: str, entries: list[str]) -> set[str]:
    """Caches, sockets and temp files by name, and anything that is not a file, folder or link."""
    skipped = set()
    for entry in entries:
        try:
            mode = os.lstat(os.path.join(directory, entry)).st_mode
        except OSError:
            skipped.add(entry)
            continue
        if entry == "__pycache__" or entry.endswith(_UNCOPYABLE_SUFFIXES) or not (
                stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            skipped.add(entry)
    return skipped


def _remove(entry: Path) -> None:
    if entry.is_symlink() or not entry.is_dir():
        entry.unlink(missing_ok=True)
    else:
        shutil.rmtree(entry, ignore_errors=True)


def _finish(staging: Path, ctx: Context, source: Source, soul: str) -> None:
    from hermes.cli.commands._profile_create import PLACEHOLDER_ENV, write_private

    if not os.path.lexists(staging / ".env"):
        write_private(staging / ".env", PLACEHOLDER_ENV)
    config = staging / "config.yaml"
    if config.is_file():
        before = _read(config)
        text, _, migrated = configured_text(source, ctx, current=before.decode("utf-8", errors="replace"))
        _write_if_changed(config, text.encode("utf-8"))
        # The old migration wrote it owner-only; its other edits kept the mode. No access for others either way.
        os.chmod(config, (0o600 if migrated else stat.S_IMODE(config.stat().st_mode)) & ~0o007)
    if not os.path.lexists(staging / "SOUL.md"):
        (staging / "SOUL.md").write_text(soul, encoding="utf-8")
    if ctx.args.description and ctx.args.description.strip():
        names.write_meta(staging, {"description": ctx.args.description.strip(), "description_auto": False})
    if not ctx.args.clone_all:  # the old --clone reached the home skeleton reading what it copied
        names.initialize_home(staging)


def configured_text(source: Source, ctx: Context, *, current: str | None = None,
                    dry_run: bool = False) -> tuple[str, Mapping[str, Any], bool]:
    """The clone's config.yaml text and data: the source's with the multiplexer's flag (`--clone`)
    and the channels (unless kept) taken out, no per-install update channels, and (`--clone`)
    migrated to the current schema."""
    from hermes.core.config import yaml

    args = ctx.args
    if current is None:
        current = _read(source.path / "config.yaml").decode("utf-8", errors="replace")
    try:
        doc = yaml.Document(current)
    except yaml.YamlError:
        return current, {}, False
    if not args.clone_all:
        _drop(doc, [("multiplex_profiles",), ("gateway", "multiplex_profiles")])
    if not args.clone_channels:
        _drop(doc, channels.config_paths(doc.data))
    update = doc.data.get("update")
    if isinstance(update, dict) and "installs" in update:
        doc.delete(("update", "installs")) if len(update) > 1 else doc.delete(("update",))
    migrated = not args.clone_all and _migrate(doc, current, dry_run)
    if doc.text == current:
        return current, doc.data, migrated
    # The old writers wrote what they changed as plain UTF-8 with LF line ends.
    return doc.text.removeprefix("\ufeff").replace("\r\n", "\n"), doc.data, migrated


def _drop(doc: Document, paths: list[tuple[str, ...]]) -> None:
    """Delete *paths*; a `gateway` section left empty goes too."""
    had_gateway = isinstance(doc.data.get("gateway"), dict)
    for path in paths:
        doc.delete(path)
    if had_gateway and doc.data.get("gateway") == {} and any(p[0] == "gateway" for p in paths):
        doc.delete(("gateway",))


def _migrate(doc: Document, text: str, dry_run: bool) -> bool:
    """Migrate *doc* in place; whether the migration wrote."""
    from hermes.core.config import migrations, schema

    if not doc.data:
        return False
    migrated = migrations.migrate(doc.data, migrations.Context(defaults=schema.defaults(), home_label="",
                                                               config_text=text))
    if migrated.effects or (migrated.refusal and dry_run):
        raise NotBuilt("hermes profile create --clone (a config.yaml that needs more than a migration)")
    if migrated.changed:
        doc.replace(migrated.doc)
    return migrated.changed


def _mirror_launch_env(staging: Path, ctx: Context) -> bool:
    """A clone whose `.env` assigns nothing takes the launch profile's keys (its bots left out)."""
    from hermes.core.config.env import EnvFile

    launch = _read(ctx.home.path / ".env")
    mine = EnvFile.parse(_read(staging / ".env")).assignments
    theirs = EnvFile.parse(launch).assignments
    if any(a.value is not None for a in mine) or not any(a.value is not None for a in theirs):
        return False
    keep = launch if ctx.args.clone_channels else channels.strip_env(launch)
    from hermes.cli.commands._profile_create import write_private_bytes

    write_private_bytes(staging / ".env", keep)
    return True


# --- the announcement ------------------------------------------------------------------------------


def lines(ctx: Context, source: Source, path: Path) -> list[str]:
    """What the old command printed about the clone, between the path and the alias."""
    args, raw = ctx.args, ctx.args.profile_name
    out = [f"Full copy from {source.label} (excluding session history, cron jobs, backups, and snapshots)."
           if args.clone_all else f"Cloned config, .env, SOUL.md, and skills from {source.label}."]
    if args.sync_imports:
        out.append(f"Import sources carried over — `hermes -p {raw} import-agent --sync` keeps pulling the same "
                   "Claude Code / Codex trees.")
    if not args.clone_channels:
        left = channels.configured(source.tree, source.env_raw, _env_values(source.env_raw))
        if left:
            flag = "--clone-all" if args.clone_all else "--clone"
            out += [f"Messaging channels were NOT cloned ({', '.join(left)}): a copied bot token or allowlist "
                    "would make two gateways fight over one bot.",
                    f"  Configure this profile's own bots:  hermes -p {raw} setup   (or the dashboard Messaging page)",
                    f"  To copy the source's channels anyway:  hermes profile create {raw} {flag} --clone-channels"]
        return out
    from hermes.cli.commands import profile as listing

    shared = listing.shared_credentials(path, source.path, ctx.home.root)
    if shared:
        out.append(f"⚠ Profile '{raw}' shares its {', '.join(shared)} credential with {source.label}: the bot can "
                   f"only belong to one profile. Give '{raw}' its own bot (hermes -p {raw} setup, or the dashboard "
                   f"Messaging page) or remove the token from '{raw}'; a multiplexed gateway parks the duplicate and "
                   "`hermes gateway migrate --multiplex` refuses until it is gone.")
    return out


# --- small readers --------------------------------------------------------------------------------


def _launch_label(ctx: Context) -> str:
    from hermes.cli.commands import profile as listing

    return listing.active_name(ctx.home)


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _tree(path: Path) -> Mapping[str, Any]:
    from hermes.core.config import yaml

    try:
        return yaml.parse(path.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}


def _env_values(raw: bytes) -> dict[str, str]:
    from hermes.core.config.env import EnvFile

    last = {a.name: a.value for a in EnvFile.parse(raw).assignments}
    return {k: v.strip() for k, v in last.items() if v and v.strip()}


def _write_if_changed(path: Path, data: bytes) -> None:
    if path.is_file() and data != path.read_bytes():
        with open(path, "r+b") as handle:  # in place: the file keeps its mode
            handle.write(data)
            handle.truncate()


def _has_entries(folder: Path) -> bool:
    try:
        return any(os.scandir(folder))
    except OSError:
        return False


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
