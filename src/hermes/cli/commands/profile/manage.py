"""`hermes profile use|show|alias|describe|rename|delete`: the verbs on one existing profile.

Each refusal reads and lands where the old command put it (most on stdout, exit 1)."""

import contextlib
import os
import sqlite3
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.profile.names import Refused, initialize_home, read_meta, write_meta, write_wrapper
from hermes.cli.context import NotBuilt
from hermes.core import home as homes
from hermes.core import liveness
from hermes.core.config.store import Unreadable
from hermes.core.profiles import names
from hermes.tools.knowledge import profiles as descriptions

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

    from hermes.cli.context import Context
    from hermes.store import Database


def use_profile(ctx: Context) -> int:
    raw = ctx.args.profile_name
    store = ctx.home.store
    try:
        profile = names.parse(raw)
        if not names.is_live(store, profile):
            raise Refused(f"Error: {names.missing(store, profile)}")
        store.write_sticky(profile)
    except homes.InvalidProfileName as refused:
        return Refused(f"Error: {refused}").report()
    except Refused as refused:
        return refused.report()
    except OSError as error:
        return Refused(f"Error: {error}").report()
    # The old message names the platform default whatever the root is, and echoes the name as typed.
    sys.stdout.write("Switched to: default (~/.hermes)\n" if raw == "default" else f"Switched to: {raw}\n")
    return 0


# --- what a profile holds ---------------------------------------------------------------------------


def model_of(home: Path) -> tuple[str | None, str | None]:
    """(model, provider) as config.yaml writes them; (None, None) when unreadable."""
    from hermes.core.config import yaml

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
    from hermes.core.config import yaml

    try:
        data = yaml.parse((home / "distribution.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None, None, None
    return data.get("name"), data.get("version"), data.get("source")


def skill_count(home: Path) -> int:
    """SKILL.md files under skills/, skipping VCS, dependency and cache trees, a skill's own support
    folders, and link loops."""
    from hermes.tools.knowledge.skills import EXCLUDED_DIRS, SUPPORT_DIRS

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


def _hosted(ctx: Context, profile: homes.ProfileId, home: Path) -> bool:
    """Check for other owners before touching the directory or asking for confirmation."""
    from hermes.cli.commands import profile as listing

    peer, host = listing.gateway(home), listing.gateway(ctx.home.root)
    if (peer and peer.by_main) or (host and host.by_main):
        raise NotBuilt(f"hermes profile {ctx.args.profile_action} (with a running gateway)")
    if peer and not (host and host.owner and peer.owner == host.owner):
        raise Refused(f"Error: the gateway of '{profile}' is running; stop it first "
                      f"(`hermes -p {profile} gateway stop`)")
    if _gateway_unit(ctx.environ, profile):
        raise NotBuilt(f"hermes profile {ctx.args.profile_action} (a profile with a gateway service)")
    if _backends(profile, home):
        raise NotBuilt(f"hermes profile {ctx.args.profile_action} (a profile with running backends)")
    from hermes.cli.commands.profile import identity as identity

    # A delete settles the root's file only: the profile's own goes with its directory.
    identity.check_stores(ctx.args.profile_action, ctx.home.root,
                          *((home,) if ctx.args.profile_action == "rename" else ()))
    memory = _config_of(home).get("memory")
    if ctx.args.profile_action == "rename" and isinstance(memory, dict) and memory.get("provider"):
        raise NotBuilt("hermes profile rename (a profile with a memory provider)")
    return host is not None


def _config_of(home: Path) -> Mapping[str, Any]:
    from hermes.core.config import yaml

    try:
        return yaml.parse((home / "config.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}


def _gateway_unit(environ: Mapping[str, str], profile: homes.ProfileId) -> bool:
    from hermes.core import paths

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
    target = homes.home_key(str(home))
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
            # Independent installations can have profiles with the same name.
            # If the home cannot be established, still protect a named backend.
            bound = _env_home(other)
            if bound is None:
                if named:
                    found.append(other)
            elif bound.key == target or (named and bound.store.home(profile).key == target):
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
    import re

    return (len(argv) >= 2 and re.match(r"^python[\d.]*w?(\.exe)?$", exe) is not None
            and os.path.basename(argv[1]).lower().rsplit(".", 1)[0] in {"hermes", "hermes-agent", "hermes-acp"})


def _selectors(argv: list[str]):
    for i, token in enumerate(argv):
        if token in ("--profile", "-p") and i + 1 < len(argv):
            yield argv[i + 1]
        elif token.startswith("--profile="):
            yield token.split("=", 1)[1]


def _env_home(pid: int) -> homes.Home | None:
    proc = Path(f"/proc/{pid}")
    try:
        entries = (proc / "environ").read_bytes().split(b"\0")
        environ = dict(os.fsdecode(entry).split("=", 1) for entry in entries if b"=" in entry)
        return homes.env_home(environ, cwd=os.readlink(proc / "cwd")) if environ else None
    except (OSError, LookupError, ValueError):
        return None


# --- delete ----------------------------------------------------------------------------------------


def _refuse_pending_move(store: homes.ProfileStore, *profiles: homes.ProfileId) -> None:
    for profile in profiles:
        if liveness.changing(store.home(profile)):
            raise Refused(f"Error: profile '{profile}' has a rename in progress. "
                          "Restart the default gateway to finish an interrupted rename.")


@contextlib.contextmanager
def _released(home: homes.Home, expected: os.stat_result) -> Generator[Database | None]:
    """A live host owns the shared routing index. Hold the name until both
    the directory and that index have been handed over."""
    from hermes.core import fs
    from hermes.store import StoreError, open_existing_state

    try:
        with liveness.release_profile(home, expected=expected):
            routes = open_existing_state(home.root)
            with contextlib.closing(routes) if routes else contextlib.nullcontext():
                yield routes
    except (StoreError, sqlite3.Error, liveness.ProfileBusy, liveness.ProfileChanged, fs.LockTimeout) as error:
        raise Refused(f"Error: {error}") from None


def delete_profile(ctx: Context) -> int:
    store = ctx.home.store
    try:
        profile = _existing(ctx.args.profile_name, store, default_refusal=(
            "Cannot delete the default profile (~/.hermes).\nTo remove everything, use: hermes uninstall"))
        home = store.home(profile).path
        selected = home.lstat()
        hosted = _hosted(ctx, profile, home)
    except Refused as refused:
        return refused.report()
    except OSError as error:
        return Refused(f"Error: {error}").report()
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
        from hermes.cli.commands.profile import identity as identity

        if sticky is not None and names.canonical(sticky) == profile.name:
            print("✓ Active profile reset to default")
        if not hosted:
            settled[0] = identity.purge_deleted(ctx.home.root, profile.name)
        if wrapper is not None:
            with contextlib.suppress(OSError):
                wrapper.unlink()
                print(f"✓ Removed {wrapper}")

    try:
        _refuse_pending_move(store, profile)
        if not ctx.args.yes:
            hosted = _hosted(ctx, profile, home) or hosted
        if hosted:
            from hermes.store import profile_moves

            selected_home = store.home(profile)
            with _released(selected_home, selected) as routes:
                profile_moves.delete(selected_home, routes)
                prepare(selected_home)
        else:
            if not os.path.samestat(selected, home.lstat()):
                raise Refused("Error: The profile was moved or replaced.")
            store.delete(profile, prepare=prepare)
    except Refused as refused:
        return refused.report()
    except OSError as error:
        print(f"⚠ Could not remove {home}: {error}")
        left = names.half_deleted(store, profile)
        return Refused(f"Error: Could not remove profile directory {home}: {error}"
                             + (f". {left}" if left else "")).report()
    print(f"✓ Removed {home}")
    print(f"\nProfile '{profile}' deleted.")
    if not settled[0]:
        return Refused(f"Error: Profile '{profile}' was deleted, but its session/routing identity settlement "
                             f"is still pending — run: hermes profile purge-identity {profile}").report()
    return 0


def _existing(raw: str, store: homes.ProfileStore, *, default_refusal: str) -> homes.ProfileId:
    """A named profile whose directory exists (live, half deleted or a shell), refused in the old words."""
    try:
        if names.canonical(raw) == "default":
            raise Refused(f"Error: {default_refusal}")
        profile = names.parse(raw)
    except homes.InvalidProfileName as refused:
        raise Refused(f"Error: {refused}") from None
    if not store.home(profile).path.is_dir():
        raise Refused(f"Error: {names.unknown(profile)}")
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


def show_profile(ctx: Context) -> int:
    from hermes.cli.commands.profile import gateway_running

    raw, store = ctx.args.profile_name, ctx.home.store
    profile = _live(raw, store)
    if profile is None:
        return Refused(_no_profile(raw, store)).report()
    home = store.home(profile).path
    model, provider = model_of(home)
    running = gateway_running(ctx.home.root, profile, ctx.environ)
    dist, version, source = distribution_of(home)
    alias = names.alias_map(ctx.environ).get(profile.name)
    display = str(read_meta(home).get("display_name") or "").strip()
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


def alias_profile(ctx: Context) -> int:
    raw, store, environ = ctx.args.profile_name, ctx.home.store, ctx.environ
    custom = ctx.args.alias_name
    alias = custom or raw
    refusal = names.alias_refusal(alias)
    if refusal is not None:
        return Refused(f"Error: {refusal}").report()
    exists = _live(raw, store) is not None
    if ctx.args.remove:  # runs without the profile: an orphan alias outlives it
        if custom and not exists:  # orphan cleanup is `alias <alias> --remove`
            return Refused(_no_profile(raw, store)).report()
        wrapper = names.our_wrapper(environ, names.canonical(alias))
        removed = False
        if wrapper is not None:
            with contextlib.suppress(OSError):
                wrapper.unlink()
                removed = True
        if removed:
            print(f"✓ Removed alias '{alias}'")
        elif not exists:
            return Refused(f"Error: No alias '{alias}' and no profile '{raw}'. `hermes doctor` lists orphan "
                                 "aliases.").report()
        else:
            print(f"No alias '{alias}' found to remove.")
        return 0
    if not exists:
        return Refused(_no_profile(raw, store)).report()
    collision = names.alias_collision(alias, ctx.home, environ)
    if collision:
        return Refused(f"Error: {collision}").report()
    path = write_wrapper(names.canonical(alias), names.canonical(raw), environ)
    if path is not None:
        print(f"✓ Alias created: {path}")
        if not names.wrapper_dir_on_path(environ):
            print(f"⚠ {names.wrapper_dir(environ)} is not in your PATH.")
    return 0


# --- describe ------------------------------------------------------------------------------------


def describe_profile(ctx: Context) -> int:
    args = ctx.args
    raw, text = args.profile_name, args.text
    checks = ((args.all_missing and not args.auto, "--all requires --auto"),
              (args.all_missing and (text or raw), "--all is mutually exclusive with a profile name / --text"),
              (not args.all_missing and not raw, "profile name is required (or --all --auto)"),
              (text and args.auto, "--text is mutually exclusive with --auto"))
    for broken, message in checks:
        if broken:
            return Refused(f"profile describe: {message}", code=2, stderr=True).report()
    if args.auto:
        try:
            targets = descriptions.missing(ctx.home) if args.all_missing else [
                ctx.home.store.home(names.parse(raw, reserved_ok=True))
            ]
        except (OSError, ValueError) as error:
            return Refused(f"Error: {error}", stderr=True).report()
        if not targets:
            print("All profiles already have descriptions.")
            return 0
        done = False
        for target in targets:
            try:
                description = descriptions.describe(ctx.home, target, ctx.environ, overwrite=args.overwrite)
            except (OSError, ValueError, Unreadable) as error:
                print(f"profile describe {target.profile.name}: {error}", file=sys.stderr)
                continue
            print(f"Described '{target.profile.name}': {description}")
            done = True
        return 0 if done else 1
    try:
        home = ctx.home.path if names.canonical(raw) == "default" else ctx.home.store.home(names.parse(
            raw, reserved_ok=True)).path
    except homes.InvalidProfileName as refused:
        return Refused(f"Error: {refused}", stderr=True).report()
    meta = read_meta(home)
    if not text:
        if not home.is_dir():
            return Refused(f"Error: profile '{raw}' not found", stderr=True).report()
        description = str(meta.get("description") or "").strip()
        tag = "[auto] " if meta.get("description_auto") else ""
        print(f"{tag}{description}" if description else f"(no description set for '{raw}')")
        return 0
    if not home.is_dir():
        return Refused(f"Error: profile directory does not exist: {home}", stderr=True).report()
    meta.update(description=text.strip(), description_auto=False)
    try:
        write_meta(home, meta)
    except OSError as error:
        return Refused(f"Error: {error}", stderr=True).report()
    print(f"Description updated for '{raw}'.")
    return 0


# --- rename --------------------------------------------------------------------------------------


def rename_profile(ctx: Context) -> int:
    args, store = ctx.args, ctx.home.store
    try:
        old = names.parse(args.old_name)
        if old.is_default:
            return _name_default(store, args.new_name)
        new = names.parse(args.new_name)
        if new.is_default:
            raise Refused("Error: Cannot rename to 'default' — it is reserved.")
        source, target = store.home(old).path, store.home(new).path
        if not source.is_dir():
            raise Refused(f"Error: {names.unknown(old)}")
        if os.path.lexists(target):
            raise Refused(f"Error: {names.half_deleted(store, new) or _taken(new)}")
    except homes.InvalidProfileName as refused:
        return Refused(f"Error: {refused}").report()
    except Refused as refused:
        return refused.report()
    sticky, live = store.read_sticky(), store.state(old) is homes.ProfileState.LIVE
    moved = None
    try:
        selected = source.lstat()
        hosted = _hosted(ctx, old, source)
        _refuse_pending_move(store, old, new)
        if hosted:
            from hermes.agent import checkpoints
            from hermes.store import profile_moves

            destination = store.home(new)
            with _released(store.home(old), selected) as routes, liveness.change_lock(destination):
                moved = profile_moves.rename(store, old, destination, routes, checkpoints.move_profile)
        else:
            store.rename(old, new)
    except Refused as refused:
        return refused.report()
    except (homes.ProfileExists, OSError) as error:
        return Refused(f"Error: {error}").report()
    if live:  # the old rename ran the moved home's first-run setup on the way (a half-deleted one refused it)
        initialize_home(target)
    print(f"✓ Renamed {old} → {new}")
    if moved is None:
        _record_previous_name(target, old)
    _move_wrapper(ctx, old, new)
    if sticky is not None and names.canonical(sticky) == old.name:
        print(f"✓ Active profile updated: {new}")
    from hermes.cli.commands.profile import identity as identity

    if moved is None:
        identity.migrate_renamed(ctx.home.root, old.name, new.name, source, target)
    else:
        identity.report_checkpoints(old.name, new.name, *moved)
    print(f"\nProfile renamed: {args.old_name} → {args.new_name}\nPath: {target}\n")
    return 0


def _taken(profile: homes.ProfileId) -> str:
    return (f"A profile named '{profile}' already exists. Switch to it with `hermes profile use {profile}`, see all "
            "profiles with `hermes profile list`, or choose a different name.")


def _name_default(store: homes.ProfileStore, shown: str) -> int:
    """`rename default X` sets a display name: the default profile's home is the root itself."""
    cleaned = (shown or "").strip()
    if not cleaned:
        return Refused("Error: Display name cannot be empty.").report()
    if len(cleaned) > 64:
        return Refused(f"Error: Display name too long ({len(cleaned)} chars, max 64).").report()
    meta = read_meta(store.root)
    meta["display_name"] = cleaned
    write_meta(store.root, meta)
    print(f"✓ Display name set: {cleaned} (canonical id remains 'default')")
    return 0


def _record_previous_name(home: Path, old: homes.ProfileId) -> None:
    """Append the old name to `previous_names` (group chats re-link members by it); advisory."""
    meta = read_meta(home)
    raw = meta.get("previous_names")
    history = list(dict.fromkeys(s for s in (str(i or "").strip() for i in raw) if s)) if isinstance(raw, list) else []
    if old.name not in history:
        history.append(old.name)
    meta["previous_names"] = history
    with contextlib.suppress(OSError, NotBuilt):
        write_meta(home, meta)


def _move_wrapper(ctx: Context, old: homes.ProfileId, new: homes.ProfileId) -> None:
    wrapper = names.our_wrapper(ctx.environ, old.name)
    if wrapper is not None:
        with contextlib.suppress(OSError):
            wrapper.unlink()
    collision = names.alias_collision(new.name, ctx.home, ctx.environ)
    if collision:
        print(f"⚠ Cannot create alias '{new}' — {collision}")
        return
    write_wrapper(new.name, new.name, ctx.environ)
    print(f"✓ Alias updated: {new}")
