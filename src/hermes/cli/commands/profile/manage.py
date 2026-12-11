"""`hermes profile use|show|alias|describe|rename|delete`: the verbs on one existing profile.

Each refusal reads and lands where the old command put it (most on stdout, exit 1)."""

import contextlib
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.commands import profile as listing
from hermes.cli.commands.profile import identity as identity
from hermes.cli.commands.profile import names as names
from hermes.cli.context import NotBuilt
from hermes.cli.table.profile import (
    ProfileAlias,
    ProfileDelete,
    ProfileDescribe,
    ProfileMigrateIdentity,
    ProfilePurgeIdentity,
    ProfileRename,
    ProfileShow,
    ProfileUse,
)
from hermes.core import home as homes
from hermes.core import liveness, paths
from hermes.core.config import yaml
from hermes.tools.knowledge.skills import EXCLUDED_DIRS, SUPPORT_DIRS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context


def use_profile(ctx: Context[ProfileUse]) -> int:
    raw = ctx.args.profile_name
    store = ctx.home.store
    try:
        profile = names.parse(raw)
        if not names.is_live(store, profile):
            raise names.Refused(f"Error: {names.missing(store, profile)}")
        store.write_sticky(profile)
    except homes.InvalidProfileName as refused:
        return names.Refused(f"Error: {refused}").report()
    except names.Refused as refused:
        return refused.report()
    except OSError as error:
        return names.Refused(f"Error: {error}").report()
    # The old message names the platform default whatever the root is, and echoes the name as typed.
    sys.stdout.write("Switched to: default (~/.hermes)\n" if raw == "default" else f"Switched to: {raw}\n")
    return 0


# --- what a profile holds ---------------------------------------------------------------------------


def model_of(home: Path) -> tuple[str | None, str | None]:
    """(model, provider) as config.yaml writes them; (None, None) when unreadable."""
    try:
        tree = yaml.parse((home / "config.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None, None
    value = tree.get("model")
    if isinstance(value, str):
        return value or None, None
    if isinstance(value, dict):
        model, provider = value.get("default") or value.get("model"), value.get("provider")
        return (str(model) if model else None), (str(provider) if provider else None)
    return None, None


def distribution_of(home: Path) -> tuple[Any, Any, Any]:
    if not (home / "distribution.yaml").is_file():
        return None, None, None

    try:
        data = yaml.parse((home / "distribution.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None, None, None
    return data.get("name"), data.get("version"), data.get("source")


def skill_count(home: Path) -> int:
    """SKILL.md files under skills/, skipping VCS, dependency and cache trees, a skill's own support
    folders, and link loops."""
    count, seen = 0, set()
    for root, dirs, files in os.walk(home / "skills", followlinks=True):
        real = os.path.realpath(root)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        skill = "SKILL.md" in files
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not (skill and d in SUPPORT_DIRS)]
        count += skill
    return count


def gateway_running(ctx: Context[object], profile: homes.ProfileId, home: Path) -> bool:
    if listing.gateway_pid(home) is not None:
        return True
    if profile.is_default:
        return False
    if listing.host_owner_may_live(ctx.environ, ctx.home.root):
        raise NotBuilt("hermes profile (a live host gateway)")
    root = ctx.home.root
    if listing.gateway_pid(root) is None:
        return False
    return listing.served_by_default(root, ctx.environ)(profile.name)


def _stop_needed(ctx: Context[object], action: str, profile: homes.ProfileId, home: Path) -> None:
    """A delete or rename that would have to stop or rewire something not rebuilt yet says so first."""
    if listing.gateway_pid(home) is not None or listing.gateway_pid(ctx.home.root) is not None:
        raise NotBuilt(f"hermes profile {action} (with a running gateway)")
    if _gateway_unit(ctx.environ, profile):
        raise NotBuilt(f"hermes profile {action} (a profile with a gateway service)")
    if _backends(profile, home):
        raise NotBuilt(f"hermes profile {action} (a profile with running backends)")

    # A delete settles the root's file only: the profile's own goes with its directory.
    identity.check_stores(action, ctx.home.root,
                          *((home,) if action == "rename" else ()))
    memory = _config_of(home).get("memory")
    if action == "rename" and isinstance(memory, dict) and memory.get("provider"):
        raise NotBuilt("hermes profile rename (a profile with a memory provider)")


def _config_of(home: Path) -> Mapping[str, Any]:
    try:
        return yaml.parse((home / "config.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}


def _gateway_unit(environ: Mapping[str, str], profile: homes.ProfileId) -> bool:
    config = environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(config) if config else Path(paths.user_home(environ) or os.path.expanduser("~")) / ".config"
    units = [base / "systemd" / "user" / f"hermes-gateway-{profile.name}.service"]
    agents = Path(paths.user_home(environ) or os.path.expanduser("~")) / "Library" / "LaunchAgents"
    units.append(agents / f"ai.hermes.gateway-{profile.name}.plist")
    return any(u.exists() for u in units)


_BACKEND_TOKENS = frozenset({"serve", "dashboard", "gateway"})


def _backends(profile: homes.ProfileId, home: Path) -> list[int]:
    """Hermes backends (serve, dashboard, gateway) of this account bound to the profile by `-p` or by
    HERMES_HOME, never this process or its parents."""
    skip, pid = set(), os.getpid()
    while pid > 1 and pid not in skip:
        skip.add(pid)
        try:
            pid = int(Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    found = []
    try:
        entries = [int(e) for e in os.listdir("/proc") if e.isdigit()]
    except OSError:
        return found
    real = os.path.realpath(home)
    for other in entries:
        if other in skip:
            continue
        try:
            argv = Path(f"/proc/{other}/cmdline").read_bytes().decode(errors="replace").split("\0")[:-1]
            if Path(f"/proc/{other}").stat().st_uid != os.getuid() or not _is_hermes(argv):
                continue
            if not {t.lower() for t in argv} & _BACKEND_TOKENS:
                continue
            named = any(names.canonical(s) == profile.name for s in _selectors(argv) if s.strip())
            if named or _env_home(other) == real:
                found.append(other)
        except OSError:
            continue
    return found


def _is_hermes(argv: list[str]) -> bool:
    if not argv:
        return False
    joined, exe = " ".join(argv), os.path.basename(argv[0]).lower()
    if any(m in joined for m in ("hermes_cli.main", "hermes-gateway", "tui_gateway")) or exe.startswith("hermes"):
        return True

    return (len(argv) >= 2 and re.match(r"^python[\d.]*w?(\.exe)?$", exe) is not None
            and os.path.basename(argv[1]).lower().rsplit(".", 1)[0] in {"hermes", "hermes-agent", "hermes-acp"})


def _selectors(argv: list[str]):
    for i, token in enumerate(argv):
        if token in ("--profile", "-p") and i + 1 < len(argv):
            yield argv[i + 1]
        elif token.startswith("--profile="):
            yield token.split("=", 1)[1]


def _env_home(pid: int) -> str | None:
    try:
        environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return None
    for entry in environ:
        if entry.startswith(b"HERMES_HOME=") and len(entry) > 12:
            return os.path.realpath(entry[12:].decode(errors="replace"))
    return None


# --- delete ----------------------------------------------------------------------------------------


def delete_profile(ctx: Context[ProfileDelete]) -> int:
    store = ctx.home.store
    try:
        profile = _existing(ctx.args.profile_name, store, default_refusal=(
            "Cannot delete the default profile (~/.hermes).\nTo remove everything, use: hermes uninstall"))
    except names.Refused as refused:
        return refused.report()
    home = store.home(profile).path
    _stop_needed(ctx, "delete", profile, home)
    wrapper = names.our_wrapper(ctx.environ, profile.name)
    _summary(profile, home, wrapper)
    if not ctx.args.yes:
        sys.stdout.write("\n")
        try:
            answer: str | None = input(f"Type '{profile}' to confirm: ").strip()
        except (EOFError, KeyboardInterrupt):
            answer = None
            sys.stdout.write("\n")
        if answer != profile.name:
            sys.stdout.write("Cancelled.\n")
            return 0
    sticky, settled = store.read_sticky(), [True]

    def prepare(_home: homes.Home) -> None:
        if sticky is not None and names.canonical(sticky) == profile.name:
            print("✓ Active profile reset to default")
        settled[0] = identity.purge_deleted(ctx.home.root, profile.name)
        if wrapper is not None:
            with contextlib.suppress(OSError):
                wrapper.unlink()
                print(f"✓ Removed {wrapper}")

    try:
        store.delete(profile, prepare=prepare)
    except OSError as error:
        print(f"⚠ Could not remove {home}: {error}")
        left = names.half_deleted(store, profile)
        return names.Refused(f"Error: Could not remove profile directory {home}: {error}"
                             + (f". {left}" if left else "")).report()
    print(f"✓ Removed {home}")
    print(f"\nProfile '{profile}' deleted.")
    if not settled[0]:
        return names.Refused(f"Error: Profile '{profile}' was deleted, but its session/routing identity settlement "
                             f"is still pending — run: hermes profile purge-identity {profile}").report()
    return 0


def _existing(raw: str, store: homes.ProfileStore, *, default_refusal: str) -> homes.ProfileId:
    """A named profile whose directory exists (live, half deleted or a shell), refused in the old words."""
    try:
        if names.canonical(raw) == "default":
            raise names.Refused(f"Error: {default_refusal}")
        profile = names.parse(raw)
    except homes.InvalidProfileName as refused:
        raise names.Refused(f"Error: {refused}") from None
    if not store.home(profile).path.is_dir():
        raise names.Refused(f"Error: {names.unknown(profile)}")
    return profile


def _summary(profile: homes.ProfileId, home: Path, wrapper: Path | None) -> None:
    model, provider = model_of(home)
    skills = skill_count(home)
    dist, version, source = distribution_of(home)
    out = [f"\nProfile: {profile}", f"Path:    {home}"]
    if model:
        out.append(f"Model:   {model}" + (f" ({provider})" if provider else ""))
    if skills:
        out.append(f"Skills:  {skills}")
    if dist:
        out.append(f"Distribution: {dist}@{version or '?'}")
        if source:
            out.append(f"Installed from: {source}")
    out += ["\nThis will permanently delete:", "  • All config, API keys, memories, sessions, skills, cron jobs"]
    if wrapper is not None:
        out.append(f"  • Command alias ({wrapper})")
    print("\n".join(out))


# --- show ----------------------------------------------------------------------------------------


def show_profile(ctx: Context[ProfileShow]) -> int:
    raw, store = ctx.args.profile_name, ctx.home.store
    profile = _live(raw, store)
    if profile is None:
        return names.Refused(_no_profile(raw, store)).report()
    home = store.home(profile).path
    model, provider = model_of(home)
    running = gateway_running(ctx, profile, home)
    dist, version, source = distribution_of(home)
    alias = names.alias_map(ctx.environ).get(profile.name)
    display = str(names.read_meta(home).get("display_name") or "").strip()
    out = [f"\nProfile: {f'{display} ({raw})' if display and display != raw else raw}", f"Path:    {home}"]
    if model:
        out.append(f"Model:   {model}" + (f" ({provider})" if provider else ""))
    out += [f"Gateway: {'running' if running else 'stopped'}", f"Skills:  {skill_count(home)}",
            f".env:    {'exists' if (home / '.env').exists() else 'not configured'}",
            f"SOUL.md: {'exists' if (home / 'SOUL.md').exists() else 'not configured'}"]
    if dist:
        out.append(f"Distribution: {dist}@{version or '?'}")
        if source:
            out.append(f"Installed from: {source}")
        out.append(f"  (run `hermes profile info {raw}` for full manifest)")
    if alias:
        out.append(f"Alias:   {alias} → hermes -p {raw}  ({names.wrapper_path(ctx.environ, alias)})")
    sys.stdout.write("\n".join(out) + "\n\n")
    return 0


def _live(raw: str, store: homes.ProfileStore) -> homes.ProfileId | None:
    """The live profile *raw* names (reserved names included: an old profiles/hermes stays readable)."""
    try:
        profile = names.parse(raw, reserved_ok=True)
    except homes.InvalidProfileName:
        return None
    return profile if names.is_live(store, profile) else None


def _no_profile(raw: str, store: homes.ProfileStore) -> str:
    try:
        left = names.half_deleted(store, names.parse(raw, reserved_ok=True))
    except homes.InvalidProfileName:
        left = None
    missing = "Profile '" + raw + "' does not exist."
    return f"Error: {left or missing}"


# --- alias ---------------------------------------------------------------------------------------


def alias_profile(ctx: Context[ProfileAlias]) -> int:
    raw, store, environ = ctx.args.profile_name, ctx.home.store, ctx.environ
    custom = ctx.args.alias_name
    alias = custom or raw
    refusal = names.alias_refusal(alias)
    if refusal is not None:
        return names.Refused(f"Error: {refusal}").report()
    exists = _live(raw, store) is not None
    if ctx.args.remove:  # runs without the profile: an orphan alias outlives it
        if custom and not exists:  # orphan cleanup is `alias <alias> --remove`
            return names.Refused(_no_profile(raw, store)).report()
        wrapper = names.our_wrapper(environ, names.canonical(alias))
        removed = False
        if wrapper is not None:
            with contextlib.suppress(OSError):
                wrapper.unlink()
                removed = True
        if removed:
            print(f"✓ Removed alias '{alias}'")
        elif not exists:
            return names.Refused(f"Error: No alias '{alias}' and no profile '{raw}'. `hermes doctor` lists orphan "
                                 "aliases.").report()
        else:
            print(f"No alias '{alias}' found to remove.")
        return 0
    if not exists:
        return names.Refused(_no_profile(raw, store)).report()
    collision = names.alias_collision(alias, ctx.home, environ)
    if collision:
        return names.Refused(f"Error: {collision}").report()
    path = names.write_wrapper(names.canonical(alias), names.canonical(raw), environ)
    if path is not None:
        print(f"✓ Alias created: {path}")
        if not names.wrapper_dir_on_path(environ):
            print(f"⚠ {names.wrapper_dir(environ)} is not in your PATH.")
    return 0


# --- describe ------------------------------------------------------------------------------------


def describe_profile(ctx: Context[ProfileDescribe]) -> int:
    args = ctx.args
    raw, text = args.profile_name, args.text
    checks = ((args.all_missing and not args.auto, "--all requires --auto"),
              (args.all_missing and (text or raw), "--all is mutually exclusive with a profile name / --text"),
              (not args.all_missing and not raw, "profile name is required (or --all --auto)"),
              (text and args.auto, "--text is mutually exclusive with --auto"))
    for broken, message in checks:
        if broken:
            return names.Refused(f"profile describe: {message}", code=2, stderr=True).report()
    if args.auto:
        raise NotBuilt("hermes profile describe --auto")
    if raw is None:  # refused above: a name is required without --all
        return 2
    try:
        home = ctx.home.path if names.canonical(raw) == "default" else ctx.home.store.home(names.parse(
            raw, reserved_ok=True)).path
    except homes.InvalidProfileName as refused:
        return names.Refused(f"Error: {refused}", stderr=True).report()
    meta = names.read_meta(home)
    if not text:
        if not home.is_dir():
            return names.Refused(f"Error: profile '{raw}' not found", stderr=True).report()
        description = str(meta.get("description") or "").strip()
        tag = "[auto] " if meta.get("description_auto") else ""
        print(f"{tag}{description}" if description else f"(no description set for '{raw}')")
        return 0
    if not home.is_dir():
        return names.Refused(f"Error: profile directory does not exist: {home}", stderr=True).report()
    meta.update(description=text.strip(), description_auto=False)
    try:
        names.write_meta(home, meta)
    except OSError as error:
        return names.Refused(f"Error: {error}", stderr=True).report()
    print(f"Description updated for '{raw}'.")
    return 0


# --- rename --------------------------------------------------------------------------------------


def rename_profile(ctx: Context[ProfileRename]) -> int:
    args, store = ctx.args, ctx.home.store
    try:
        old = names.parse(args.old_name)
        if old.is_default:
            return _name_default(store, args.new_name)
        new = names.parse(args.new_name)
        if new.is_default:
            raise names.Refused("Error: Cannot rename to 'default' — it is reserved.")
        source, target = store.home(old).path, store.home(new).path
        if not source.is_dir():
            raise names.Refused(f"Error: {names.unknown(old)}")
        if os.path.lexists(target):
            raise names.Refused(f"Error: {names.half_deleted(store, new) or _taken(new)}")
    except homes.InvalidProfileName as refused:
        return names.Refused(f"Error: {refused}").report()
    except names.Refused as refused:
        return refused.report()
    _stop_needed(ctx, "rename", old, source)
    sticky, live = store.read_sticky(), store.state(old) is homes.ProfileState.LIVE
    try:
        store.rename(old, new)
    except (homes.ProfileExists, OSError) as error:
        return names.Refused(f"Error: {error}").report()
    if live:  # the old rename ran the moved home's first-run setup on the way (a half-deleted one refused it)
        names.initialize_home(target)
    print(f"✓ Renamed {old} → {new}")
    _record_previous_name(target, old)
    _move_wrapper(ctx, old, new)
    if sticky is not None and names.canonical(sticky) == old.name:
        print(f"✓ Active profile updated: {new}")

    identity.migrate_renamed(ctx.home.root, old.name, new.name, source, target)
    print(f"\nProfile renamed: {args.old_name} → {args.new_name}\nPath: {target}\n")
    return 0


def _taken(profile: homes.ProfileId) -> str:
    return (f"A profile named '{profile}' already exists. Switch to it with `hermes profile use {profile}`, see all "
            "profiles with `hermes profile list`, or choose a different name.")


def _name_default(store: homes.ProfileStore, shown: str) -> int:
    """`rename default X` sets a display name: the default profile's home is the root itself."""
    cleaned = (shown or "").strip()
    if not cleaned:
        return names.Refused("Error: Display name cannot be empty.").report()
    if len(cleaned) > 64:
        return names.Refused(f"Error: Display name too long ({len(cleaned)} chars, max 64).").report()
    meta = names.read_meta(store.root)
    meta["display_name"] = cleaned
    names.write_meta(store.root, meta)
    print(f"✓ Display name set: {cleaned} (canonical id remains 'default')")
    return 0


def _record_previous_name(home: Path, old: homes.ProfileId) -> None:
    """Append the old name to `previous_names` (group chats re-link members by it); advisory."""
    meta = names.read_meta(home)
    raw = meta.get("previous_names")
    history = list(dict.fromkeys(s for s in (str(i or "").strip() for i in raw) if s)) if isinstance(raw, list) else []
    if old.name not in history:
        history.append(old.name)
    meta["previous_names"] = history
    with contextlib.suppress(OSError, NotBuilt):
        names.write_meta(home, meta)


def _move_wrapper(ctx: Context[object], old: homes.ProfileId, new: homes.ProfileId) -> None:
    wrapper = names.our_wrapper(ctx.environ, old.name)
    if wrapper is not None:
        with contextlib.suppress(OSError):
            wrapper.unlink()
    collision = names.alias_collision(new.name, ctx.home, ctx.environ)
    if collision:
        print(f"⚠ Cannot create alias '{new}' — {collision}")
        return
    names.write_wrapper(new.name, new.name, ctx.environ)
    print(f"✓ Alias updated: {new}")


# --- identity retries ------------------------------------------------------------------------------


def _named(raw: str, what: str) -> homes.ProfileId:
    """A named profile's id for an identity retry (`main`'s `_canon_valid`, then "named profiles only")."""
    profile = names.parse(raw)   # a reserved name is refused, as main's validation refuses it
    if profile.is_default:
        raise ValueError(f"Identity {what} applies to named profiles only.")
    return profile


def purge_identity(ctx: Context[ProfilePurgeIdentity]) -> int:
    """`hermes profile purge-identity NAME`: the identity purge a delete runs, again (main
    `_profile_purge_identity`)."""
    raw, store = ctx.args.profile_name, ctx.home.store
    try:
        profile = _named(raw, "purge")
        if names.is_live(store, profile):
            raise ValueError(f"Profile '{profile}' exists; purge-identity only settles the identity of a delete that "
                             "has already completed.")
    except (ValueError, homes.InvalidProfileName) as refused:
        return names.Refused(f"Error: {refused}").report()
    if liveness.gateway(ctx.home.root) is not None:
        raise NotBuilt("hermes profile purge-identity (with a running gateway)")
    if not identity.purge_deleted(ctx.home.root, profile.name):
        return names.Refused("Error: session identity was not purged. Restart or stop the gateway, then run:\n"
                             f"    hermes profile purge-identity {raw}", stderr=True).report()
    print(f"✓ Session/routing identity purged: {raw}")
    return 0


def migrate_identity(ctx: Context[ProfileMigrateIdentity]) -> int:
    """`hermes profile migrate-identity OLD NEW`: the identity migration a rename runs, again (main
    `_profile_migrate_identity`); only the new profile has to exist."""
    old_raw, new_raw, store = ctx.args.old_name, ctx.args.new_name, ctx.home.store
    try:
        old, new = _named(old_raw, "migration"), _named(new_raw, "migration")
        new_dir = store.home(new).path
        if not new_dir.is_dir():
            raise ValueError(names.unknown(new))
    except (ValueError, homes.InvalidProfileName) as refused:
        return names.Refused(f"Error: {refused}").report()
    if liveness.gateway(ctx.home.root) is not None:
        raise NotBuilt("hermes profile migrate-identity (with a running gateway)")
    if not identity.migrate_renamed(ctx.home.root, old.name, new.name, store.home(old).path, new_dir):
        return names.Refused("Error: session identity was not migrated. Restart or stop the gateway, then run:\n"
                             f"    hermes profile migrate-identity {old_raw} {new_raw}", stderr=True).report()
    print(f"✓ Session/routing identity migrated: {old_raw} → {new_raw}")
    return 0
