"""`hermes profile list`: every profile of the root with its model, gateway state, alias and
distribution, the unfinished deletes, and the bot credentials a named profile shares with default.

A gateway of this build leases each home it serves, even when launched by Desktop or
`gateway ensure`. Older gateways use different proof: the home's `gateway.lock` is held and a pid record
(`gateway.pid`, then the lock's own) names a live process whose command line is that home's
gateway; else `gateway_state.json` says running for such a process; else, for a named profile,
the live default gateway lists it in `served_profiles` (or, with no such list, `multiplex_profiles`
is on). Cases not built yet raise `NotBuilt` before any output: a machine-wide host-gateway record
that may name a live owner (its served set comes from its control socket), a `profiles/` this process
may not list, a launcher shape not handled, and a `${VAR}` in a bot
credential.
"""

import contextlib
import itertools
import json
import os
import re
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt
from hermes.core import home as homes
from hermes.core import liveness, paths, proc
from hermes.core.profiles.names import alias_map

if TYPE_CHECKING:
    from hermes.cli.context import Context

# The env keys that make an adapter connect as a bot, from the old platform registry
# (`hermes_cli.profile_channels.credential_env_keys`, bundled platforms).
_CREDENTIALS = {
    "BLUEBUBBLES_PASSWORD": "bluebubbles", "BUZZ_PRIVATE_KEY": "buzz", "DINGTALK_CLIENT_ID": "dingtalk",
    "DINGTALK_CLIENT_SECRET": "dingtalk", "DISCORD_BOT_TOKEN": "discord", "EMAIL_PASSWORD": "email",
    "FEISHU_APP_ID": "feishu", "FEISHU_APP_SECRET": "feishu", "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON": "google_chat",
    "HASS_TOKEN": "homeassistant", "LINE_CHANNEL_ACCESS_TOKEN": "line", "LINE_CHANNEL_SECRET": "line",
    "MATRIX_ACCESS_TOKEN": "matrix", "MATRIX_PASSWORD": "matrix", "MATTERMOST_TOKEN": "mattermost",
    "PHOTON_PROJECT_ID": "photon", "PHOTON_PROJECT_SECRET": "photon", "QQ_APP_ID": "qqbot",
    "QQ_CLIENT_SECRET": "qqbot", "SLACK_APP_TOKEN": "slack", "SLACK_BOT_TOKEN": "slack",
    "TEAMS_CLIENT_ID": "teams", "TEAMS_CLIENT_SECRET": "teams", "TELEGRAM_BOT_TOKEN": "telegram",
    "TWILIO_ACCOUNT_SID": "sms", "TWILIO_AUTH_TOKEN": "sms", "WECOM_BOT_ID": "wecom",
    "WECOM_CALLBACK_CORP_SECRET": "wecom_callback", "WECOM_SECRET": "wecom", "WEIXIN_TOKEN": "weixin",
    "WHATSAPP_CLOUD_ACCESS_TOKEN": "whatsapp_cloud", "YUANBAO_APP_ID": "yuanbao", "YUANBAO_APP_SECRET": "yuanbao",
}
_TRUE, _FALSE = frozenset({"1", "true", "yes", "on"}), frozenset({"0", "false", "no", "off"})
_NOT_A_MAPPING: Mapping[str, Any] = MappingProxyType({})
_HOST_ROLES = ("gateway", "serve", "desktop-serve")


def list_profiles(ctx: Context) -> int:
    home, environ = ctx.home, ctx.environ
    store = home.store
    try:
        named = store.profiles()
        unfinished = store.profiles(frozenset({homes.ProfileState.DELETE_INCOMPLETE}))
    except PermissionError:
        # A backend denied profiles/ lists only its own profile.
        raise NotBuilt("hermes profile list (this home's case)") from None
    if named and host_owner_may_live(environ, home.root):
        raise NotBuilt("hermes profile list (this home's case)")  # its served set comes from its control socket
    homes_by_name = {"default": home.root, **{p.name: store.profiles_dir / p.name for p in named}}
    trees = {name: _yaml(path / "config.yaml") for name, path in homes_by_name.items()}
    active = active_name(home)
    _warn_if_broken(home.path / "config.yaml")
    aliases = alias_map(environ) if named else {}
    running = _gateways(home.root, [p.name for p in named], trees["default"], environ)
    lines = ["", f" {'Profile':<16} {'Model':<28} {'Gateway':<12} {'Alias':<12} {'Distribution'}",
             f" {'─' * 15}    {'─' * 27}    {'─' * 11}    {'─' * 11}    {'─' * 20}"]
    for name, path in homes_by_name.items():
        marker = " ◆" if name == active else "  "
        model = (_model(trees[name]) or "—")[:26]
        alias = aliases.get(name, "—") if name != "default" else "—"
        lines.append(f"{marker}{_label(name, path):<15} {model:<28} {'running' if running[name] else 'stopped':<12} "
                     f"{alias:<12} {_distribution(path)}")
    lines += [f"  {p.name:<15} {'—':<28} {'delete incomplete':<12}" for p in unfinished]
    lines.append("")
    lines += [homes.delete_incomplete_message(p, store.profiles_dir / p.name) for p in unfinished]
    lines += [""] if unfinished else []
    lines += _shared_credential_warnings(home.root, homes_by_name, trees)
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def profile_status(ctx: Context) -> int:
    """Bare `hermes profile`: the active profile, its home, and (for a profile of the root) its
    model, gateway, skill count and alias, as the list computes them."""
    from hermes.cli.commands.profile.manage import skill_count

    home, environ = ctx.home, ctx.environ
    active = active_name(home)
    try:
        named = [p.name for p in home.store.profiles()] if active != "custom" else []
    except PermissionError:
        raise NotBuilt("hermes profile (this home's case)") from None
    if named and host_owner_may_live(environ, home.root):
        raise NotBuilt("hermes profile (this home's case)")  # its served set comes from its control socket
    account = paths.user_home(environ) or os.path.expanduser("~")
    try:
        shown = "~/" + home.path.relative_to(account).as_posix()
    except ValueError:
        shown = str(home.path)
    if active == "custom":
        sys.stdout.write(f"\nActive profile: custom\nPath:           {shown}\n\n")
        return 0
    _warn_if_broken(home.path / "config.yaml")
    tree = _yaml(home.path / "config.yaml")
    lines = ["", f"Active profile: {_label(active, home.path)}", f"Path:           {shown}"]
    model, section = _model(tree), (tree or {}).get("model")
    provider = section.get("provider") if isinstance(section, dict) else None
    if model:
        lines.append(f"Model:          {model}" + (f" ({provider})" if provider else ""))
    root_tree = tree if active == "default" else _yaml(home.root / "config.yaml")
    running = _gateways(home.root, [n for n in named if n == active], root_tree, environ)[active]
    lines += [f"Gateway:        {'running' if running else 'stopped'}",
              f"Skills:         {skill_count(home.path)} installed"]
    alias = (alias_map(environ) if named or active != "default" else {}).get(active)
    if alias:
        lines.append(f"Alias:          {alias} → hermes -p {active}")
    sys.stdout.write("\n".join(lines) + "\n\n")
    return 0


def _host_record(environ: Mapping[str, str]) -> Path:
    override = environ.get("HERMES_GATEWAY_LOCK_DIR")
    if override:
        return Path(override) / "host-gateway.json"
    state = environ.get("XDG_STATE_HOME") or ""
    base = Path(state) if os.path.isabs(state) else Path(paths.user_home(environ) or "~") / ".local" / "state"
    return base / "hermes" / "gateway-locks" / "host-gateway.json"


def host_owner_may_live(environ: Mapping[str, str], root: Path) -> bool:
    """Whether the machine-wide host-gateway record may name a live owner of *root*'s profiles.
    Only a live owner's served set (asked over its control socket) can mark a named profile running;
    a record that is foreign, unreadable, malformed, of another protocol, without a start stamp,
    whose host lock nobody holds or whose pid is gone names no one. Nor does one launched from
    another root: the record is per OS user, and a second home's gateway serving its own `default`
    is a name collision, never coverage (main 304cf75bbd, #121352)."""
    path = _host_record(environ)
    try:
        if sys.platform != "win32" and any(p.stat().st_uid != os.getuid() for p in (path, path.parent)):
            return False  # written by another account: not a record at all
    except OSError:
        return False
    record = _read_json(path)
    if record is None or record.get("protocolVersion") != 1 or record.get("role") not in _HOST_ROLES:
        return False
    launched = record.get("home")
    if isinstance(launched, str) and launched and os.path.isabs(launched) \
            and homes.home_key(str(homes.Home.at(launched).root)) != homes.home_key(str(root)):
        return False
    pid, start, created = record.get("pid"), record.get("startTime"), record.get("createTime")
    stamped = isinstance(created, (int, float)) or (type(start) is int and start > 0)
    lock = path.parent / f"host-{record['role']}.lock"
    if not isinstance(pid, int) or pid <= 0 or not stamped or not lock.exists():
        return False
    return lock_held(lock) and proc.ProcessId.read(pid) is not None

def active_name(home: homes.Home) -> str:
    """The row `◆` marks: the process home's profile; `custom` (no row) for any other directory."""
    here, root = os.path.realpath(home.path), os.path.realpath(home.root)
    if here == root:
        return "default"
    parent, name = os.path.split(here)
    named = parent == os.path.realpath(home.root / homes.PROFILES_DIR) and homes.PROFILE_ID_RE.fullmatch(name)
    return name if named else "custom"


def _yaml(path: Path) -> Mapping[str, Any] | None:
    """A YAML file's mapping: `{}` when absent or empty, `_NOT_A_MAPPING` when its top level is
    something else, None when unreadable or invalid."""
    from hermes.core.config import yaml

    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        return yaml.parse(raw.decode("utf-8-sig"))
    except yaml.NotAMapping as top:
        return _NOT_A_MAPPING if top.value else {}  # the old readers took an empty or false document as no settings
    except (UnicodeDecodeError, yaml.YamlError):
        return None


def _warn_if_broken(path: Path) -> None:
    """The old startup's notice when the process home's config.yaml is not settings: one line for
    the log handler and one for the user, both on stderr, and for a malformed file a `corrupt` copy
    under backups/config. The details repeat the old reader's own error text."""
    from hermes.core.config import yaml

    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return
    except OSError as error:
        fix = ("Fix the file permissions or move it aside first." if isinstance(error, PermissionError)
               else "Try again; run `hermes config check` if it keeps failing.")
        _config_notice(f"Your settings file ({path}) could not be read. {_DEFAULTS_NOTE} {fix}", str(error))
        return
    where = ""
    try:
        yaml.parse(raw.decode("utf-8"))
        return
    except UnicodeDecodeError as error:
        details = str(error)
    except yaml.NotAMapping as top:
        if not top.value:
            return
        kind = type(top.value)
        name = kind.__name__ if kind.__module__ == "builtins" else f"{kind.__module__}.{kind.__qualname__}"
        details = (f"'{name}' object has no attribute 'items'" if isinstance(top.value, (str, list))
                   else f"argument of type '{name}' is not a container or iterable")
    except yaml.YamlError as error:
        cause = error.__cause__
        mark = getattr(cause, "problem_mark", None) or getattr(cause, "context_mark", None)
        if cause is None or mark is None:
            # Duplicate or non-scalar keys: the old reader words them its own way.
            raise NotBuilt("hermes profile list (this home's case)") from None
        where, details = f"line {mark.line + 1}", " ".join(str(getattr(cause, "problem", None) or cause).split())
    saved = _backup_corrupt(path, raw)
    message = (f"Your settings file ({path}) has a formatting error{f' at {where}' if where else ''}. {_DEFAULTS_NOTE} "
               f"Open it with `hermes config edit`, fix {where or 'the problem'}, then run `hermes config check`."
               + (f" A copy of the broken file was saved to {saved}." if saved else ""))
    _config_notice(message, details)


_DEFAULTS_NOTE = "Hermes is running on default settings until it is fixed, so none of your saved settings are applied."
_KEEP_BACKUPS = 5


def _config_notice(message: str, details: str) -> None:
    sys.stderr.write(f"{message} Details: {details}\n⚠️  hermes config: {message}\n    Details: {details}\n")


def _backup_corrupt(path: Path, raw: bytes) -> Path | None:
    """`backups/config/config.yaml.corrupt.<stamp>` holding *raw* (0600), unless the newest such copy
    already does; only the newest five are kept. None when skipped or not writable."""
    import time

    folder, prefix = path.parent / "backups" / "config", f"{path.name}.corrupt."
    if not raw:
        return None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        existing = sorted((p for p in folder.iterdir() if p.name.startswith(prefix) and p.is_file()),
                          key=lambda p: p.name, reverse=True)
        if existing and existing[0].read_bytes() == raw:
            return None
        target = folder / f"{prefix}{time.strftime('%Y%m%d-%H%M%S')}"
        if os.path.lexists(target):
            return None
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        for stale in existing[_KEEP_BACKUPS - 1:]:
            stale.unlink(missing_ok=True)
    except OSError:
        return None
    return target


def _model(tree: Mapping[str, Any] | None) -> str | None:
    """`model` as written in the user's config.yaml: a string, or a mapping's `default`/`model`. A
    value that is not text is no model name (the old renderer raised TypeError on one)."""
    value = (tree or {}).get("model")
    if isinstance(value, dict):
        value = value.get("default") or value.get("model")
    return value if isinstance(value, str) else None


def _label(name: str, path: Path) -> str:
    meta = _yaml(path / "profile.yaml") or {}
    display = str(meta.get("display_name") or "").strip()
    return f"{display} ({name})" if display and display != name else name


def _distribution(path: Path) -> str:
    meta = _yaml(path / "distribution.yaml") if (path / "distribution.yaml").is_file() else None
    name, version = (meta.get("name"), meta.get("version")) if meta else (None, None)
    return f"{name}@{version or '?'}"[:30] if name else "—"


# --- gateway liveness -------------------------------------------------------------------------


def _gateways(root: Path, named: list[str], root_tree: Mapping[str, Any] | None,
              environ: Mapping[str, str]) -> dict[str, bool]:
    host = gateway(root)
    running = {"default": host is not None}
    # A host that leases its peers can be between a park and the next state publication.
    # Only older hosts need the roster (or config) fallback.
    served = _served(root, root_tree, environ) if host and host.by_main and named else None
    for name in named:
        running[name] = gateway(root / homes.PROFILES_DIR / name) is not None or (
            served is not None and served(name))
    return running


def _served(root: Path, root_tree: Mapping[str, Any] | None, environ: Mapping[str, str]):
    """Which named profiles the live default gateway multiplexes: its recorded `served_profiles`
    (a blank entry made every old reader fail, so it serves none), else the explicit opt-in."""
    roster = (_read_json(root / "gateway_state.json") or {}).get("served_profiles")
    if isinstance(roster, list):
        names = [str(p) for p in roster]
        if any(n and not n.strip() for n in names):
            return lambda _name: False
        served = {"default" if n.strip().casefold() == "default" else n.strip().lower() for n in names if n}
        return served.__contains__
    on = _multiplex_flag(root_tree, environ)
    return lambda _name: on


def gateway_running(root: Path, profile: homes.ProfileId, environ: Mapping[str, str]) -> bool:
    if not profile.is_default and host_owner_may_live(environ, root):
        raise NotBuilt("hermes profile (a live host gateway)")
    names = [] if profile.is_default else [profile.name]
    return _gateways(root, names, _yaml(root / "config.yaml"), environ)[profile.name]


def _multiplex_flag(tree: Mapping[str, Any] | None, environ: Mapping[str, str]) -> bool:
    raw = environ.get("GATEWAY_MULTIPLEX_PROFILES", "").strip().lower()
    if raw in _TRUE or raw in _FALSE:
        return raw in _TRUE
    if tree is None:
        return False
    section = tree["gateway"] if isinstance(tree.get("gateway"), dict) else {}
    value = tree.get("multiplex_profiles")
    value = section.get("multiplex_profiles") if value is None else value
    if isinstance(value, str):
        token = value.strip().lower()
        return token not in _FALSE
    return bool(value)


def gateway(home: Path) -> liveness.Running | None:
    """Current gateways lease every home. Verify older pid files against the actual launcher."""
    active = liveness.gateway(home)
    if active is not None and not active.by_main:
        return active
    pid = _legacy_pid(home)
    return liveness.Running(pid, None, by_main=True) if pid is not None else None


def _legacy_pid(home: Path) -> int | None:
    if lock_held(home / "gateway.lock"):
        for name in ("gateway.pid", "gateway.lock"):
            found = _read_json(home / name, bare_pid=True)
            record = found or {}
            pidns = record.get("pidns")
            if pidns is not None and sys.platform.startswith("linux") and pidns != proc.pid_namespace():
                continue  # a pid of another namespace names nothing here
            pid = _live_pid(record)
            if pid is not None and not _home_conflicts(record, home) and _is_gateway_of(record, pid, home):
                return pid
    # A launch-service gateway can run with no gateway.pid: its own state record is the next proof.
    state = _read_json(home / "gateway_state.json") or {}
    phase = state.get("gateway_state")
    if isinstance(phase, (list, dict)) or phase in (None, "stopped", "startup_failed"):
        return None
    pid = _live_pid(state)
    if pid is None or _home_conflicts(state, home) or not _is_gateway_of(state, pid, home):
        return None
    return pid


def lock_held(lock: Path) -> bool:
    from hermes.core import fs

    try:
        fd = os.open(lock, os.O_RDWR | os.O_APPEND)
    except PermissionError:
        return True  # unknown ownership counts as held
    except OSError:
        return False
    try:
        if not fs.try_lock(fd):
            return True
        fs.unlock(fd)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def _read_json(path: Path, *, bare_pid: bool = False) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return None
    try:
        value = json.loads(raw) if raw else None
    except ValueError:  # a legacy pid file holds a bare integer
        value = None
        if bare_pid:
            with contextlib.suppress(ValueError):
                value = int(raw)
    except RecursionError:
        return None
    if bare_pid and isinstance(value, int):
        return {"pid": value}
    return value if isinstance(value, dict) else None


def _live_pid(record: dict[str, Any]) -> int | None:
    """The record's pid when it runs now and its start time matches the recorded one (raw
    `/proc` ticks, which are the kernel's ticks: Linux fixes USER_HZ at 100)."""
    try:
        pid = int(record["pid"])
        live = proc.ProcessId.read(pid)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if live is None:
        return None
    start = record.get("start_time")
    return None if start is not None and live.start_ticks is not None and start != live.start_ticks else pid


def _home_conflicts(record: dict[str, Any], home: Path) -> bool:
    recorded = record.get("hermes_home")
    if not isinstance(recorded, str) or not recorded.strip():
        return False  # an unstamped record proves nothing either way
    try:
        return _canon(recorded) != _canon(home)
    except (OSError, RuntimeError, ValueError):
        return True


def _canon(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).expanduser().resolve(strict=False)))


def _is_gateway_of(record: dict[str, Any], pid: int, home: Path) -> bool:
    """The live command line wins over the record; the record's argv counts only when the
    command line cannot be read."""
    command = _cmdline(pid)
    if command is None:
        argv = record.get("argv")
        return (record.get("kind") == "hermes-gateway" and isinstance(argv, list) and bool(argv)
                and _subcommand(" ".join(str(part) for part in argv)) in ("run", "restart"))
    return _subcommand(command) in ("run", "restart") and _belongs(command, home)


def _cmdline(pid: int) -> str | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        raw = b""
    if raw:
        return raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip() or None
    if sys.platform == "win32":
        return None
    import subprocess

    try:  # a kernel thread (empty cmdline) or no /proc: ps prints `[name]` or the command
        result = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def _subcommand(command: str) -> str | None:
    """The gateway subcommand a Hermes command line runs, or None when it is not a gateway."""
    try:
        raw_tokens = shlex.split(command, posix=False)
    except ValueError:
        raw_tokens = command.split()
    cased = [t.strip("\"'").replace("\\", "/") for t in raw_tokens]
    if cased and _inline_flag(cased) is not None:  # `python -c SRC ...`: the argv is SRC's data
        cased = _bootstrap_argv(cased) or []
    tokens = [t.lower() for t in cased]
    if not tokens or tokens[0].rsplit("/", 1)[-1] == "osascript":
        return None
    bases = [t.rsplit("/", 1)[-1] for t in tokens]
    if (any(t == "gateway/run.py" or t.endswith("/gateway/run.py") for t in tokens)
            or any(a == "-m" and b == "gateway.run" for a, b in itertools.pairwise(tokens))
            or {"desktop-gateway.py", "hermes-gateway", "hermes-gateway.exe"} & set(bases)):
        return "run"
    joined = " ".join(tokens)
    launched = "hermes_cli.main" in joined or "hermes_cli/main.py" in joined
    if not launched and not {"hermes", "hermes.exe"} & set(bases):
        return None
    kept = [t for i, t in enumerate(tokens) if t not in ("--profile", "-p") and not t.startswith(("--profile=", "-p="))
            and not (i and tokens[i - 1] in ("--profile", "-p"))]
    if "gateway" not in kept:
        return None
    rest = kept[kept.index("gateway") + 1:]
    return None if {"-h", "--help"} & set(rest) else next((t for t in rest if not t.startswith("-")), "run")


def _belongs(command: str, home: Path) -> bool:
    """A named home's gateway carries `-p <name>` or `HERMES_HOME=<home>`; the default's names no
    other profile and no other home."""
    lowered = command.lower().replace("\\", "/")
    home_lc = str(home).lower().replace("\\", "/").rstrip("/")
    flag = _profile_flag(command)
    if home.parent.name == homes.PROFILES_DIR and home.name != "default":
        return flag == home.name.lower() or _names_home(lowered, home_lc)
    return flag in (None, "default") and (not _home_assignments(lowered) or _names_home(lowered, home_lc))


def _profile_flag(command: str) -> str | None:
    tokens = [t.lower() for t in _bootstrap_argv(command.split()) or command.split()]
    for i, token in enumerate(tokens):
        if token.startswith("--profile="):
            return token.partition("=")[2]
        if token in ("-p", "--profile") and i + 1 < len(tokens):
            return tokens[i + 1]
    return None


def _home_assignments(command_lc: str) -> list[str]:
    pattern = r"(?:^|\s)hermes_home=(?:\"([^\"]*)\"|'([^']*)'|(\S+))"
    return [next(g for g in m.groups() if g is not None).rstrip("/") for m in re.finditer(pattern, command_lc)]


def _names_home(command_lc: str, home_lc: str) -> bool:
    return home_lc in _home_assignments(command_lc) or re.search(
        rf"(?:^|\s)hermes_home={re.escape(home_lc)}/?(?=\s|$)", command_lc) is not None


def _inline_flag(tokens: list[str]) -> int | None:
    """Index of `-c` when *tokens* (case kept) run inline source, walking interpreter options."""
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token == "--" or not token.startswith("-") or token == "-":
            return None
        if token in ("--check-hash-based-pycs", "--jit"):
            index += 2
            continue
        if token.startswith("--"):
            index += 1
            continue
        for position, letter in enumerate(token[1:]):
            if letter == "c":
                return index
            if letter in "QWX":  # takes the rest of the cluster, or the next token, as its operand
                index += 1 if token[position + 2:] else 2
                break
        else:
            index += 1
    return None


_Q = r"""['"]?"""
# The inline sources of the POSIX launchers old Hermes published: they run the entry point in this
# process, so the argv after the source is this process's own (`hermes_cli._launchers`, the
# bundled payload's `bin/hermes`). Their first statements differ, so at most one matches.
_LAUNCHERS = (
    re.compile(r"import os, re, sys\s.*\bfrom\s+(?P<target>[\w.]+)\s+import\s+(?P<func>\w+)\b.*"
               r"\bsys\.exit\(\s*(?P=func)\(\)\s*\)", re.DOTALL),
    re.compile(rf"import os, site, sys;\s*sys\.argv\[0\]\s*=\s*{_Q}[\w.-]+{_Q};\s*site\.addsitedir\("
               rf"os\.environ\[{_Q}HERMES_SITE{_Q}\]\);\s*from\s+(?P<target>hermes_cli\.main)\s+import\s+"
               r"main\s*;\s*sys\.exit\(\s*main\(\)\s*\)"),
)


def _bootstrap_argv(tokens: list[str]) -> list[str] | None:
    """*tokens* as `python -m <module> <argv...>` when they run a launcher's `-c` source; None
    when they run no inline source. Any other inline source (the store and Windows launchers,
    venv_sync's relaunch, the restart watcher) is left to the old matcher."""
    index = _inline_flag(tokens)
    if index is None:
        return None
    for end in range(index + 1, len(tokens)):
        if not tokens[end].rstrip().endswith(")"):
            continue
        match = next(filter(None, (p.fullmatch(" ".join(tokens[index + 1:end + 1]).strip()) for p in _LAUNCHERS)), None)
        if match is not None:
            argv = tokens[end + 1:]
            if "func" in match.groupdict() and argv[:1] == ["--run-module"] and len(argv) > 1:
                return [tokens[0], "-m", *argv[1:]]  # the launcher's own `--run-module <module>` switch
            return [tokens[0], "-m", match["target"], *argv]
    raise NotBuilt("hermes profile list (this home's case)")


# --- shared bot credentials ----------------------------------------------------------------------


def _shared_credential_warnings(root: Path, homes_by_name: dict[str, Path],
                                trees: dict[str, Mapping[str, Any] | None]) -> list[str]:
    """One warning per named profile whose bot credential equals the default's, byte for byte."""
    if len(homes_by_name) == 1:
        return []
    marked = _run_elsewhere(root)
    theirs, theirs_cfg = _env_credentials(root, marked), _platform_tokens(trees["default"])
    lines = []
    for name, path in homes_by_name.items():
        mine_cfg = _platform_tokens(trees[name])
        if name == "default" or mine_cfg is None or theirs_cfg is None:
            continue  # an unreadable config.yaml skips the check, as the old reader's error did
        shared = {_CREDENTIALS[k] for k, v in _env_credentials(path, marked).items() if theirs.get(k) == v}
        shared |= {pid for pid, token in mine_cfg.items() if theirs_cfg.get(pid) == token}
        # main loads both profiles' plugins here, for platforms a plugin declares shareable
        # (`credential_exclusive=False`). Plugins written for main's old contract are not loaded by
        # this build and plugin API 1 declares no platforms, so every shared bot is a collision.
        if shared and any(trees[n] is _NOT_A_MAPPING for n in ("default", name)):
            raise NotBuilt("hermes profile list (this home's case)")  # main's config warnings for such a file
        if shared:
            platforms = ", ".join(sorted(shared))
            lines.append(
                f"⚠ Profile '{name}' shares its {platforms} credential with default: the bot can only belong to "
                f"one profile. Give '{name}' its own bot (hermes -p {name} setup, or the dashboard Messaging page) "
                f"or remove the token from '{name}'; a multiplexed gateway parks the duplicate and "
                "`hermes gateway migrate --multiplex` refuses until it is gone.")
    return lines + ([""] if lines else [])


def shared_credentials(home: Path, source: Path, root: Path) -> list[str]:
    """The platforms whose bot credential in *home* (`.env` key or config.yaml token) equals
    *source*'s, byte for byte: the bots the two would fight over."""
    marked = _run_elsewhere(root)
    mine, theirs = _env_credentials(home, marked), _env_credentials(source, marked)
    shared = {_CREDENTIALS[k] for k, v in mine.items() if theirs.get(k) == v}
    mine_cfg = _platform_tokens(_yaml(home / "config.yaml")) or {}
    theirs_cfg = _platform_tokens(_yaml(source / "config.yaml")) or {}
    shared |= {pid for pid, token in mine_cfg.items() if theirs_cfg.get(pid) == token}
    return sorted(shared)


def _run_elsewhere(root: Path):
    """Whether a plugin runs a home's profile elsewhere (`<root>/profiles_run_elsewhere/<id>.json`):
    such a home's `.env` is that backend's, so no credential of it is read here."""
    folder = root / "profiles_run_elsewhere"
    try:
        names = os.listdir(folder)
    except (FileNotFoundError, PermissionError):
        return lambda _home: False
    except OSError:
        return lambda _home: True  # an unreadable marker folder marks every profile
    marked = [n[:-5] for n in names
              if n.endswith(".json") and (n == "default.json" or homes.PROFILE_ID_RE.fullmatch(n[:-5]))]

    def covers(home: Path) -> bool:
        for name in marked:
            other = root if name == "default" else root / homes.PROFILES_DIR / name
            try:
                if other == home or os.path.samefile(other, home):
                    return True
            except OSError:
                continue
        return False

    return covers


def _env_credentials(home: Path, marked) -> dict[str, str]:
    from hermes.core.config.env import EnvFile

    path = home / ".env"
    if marked(home) or not path.is_file():
        return {}
    try:
        assignments = EnvFile.parse(path.read_bytes()).assignments
    except OSError:
        return {}
    last = {a.name: a.value for a in assignments}  # a later bare `NAME` line unsets it
    values = {k: v.strip() for k, v in last.items() if k in _CREDENTIALS and v and v.strip()}
    if any("${" in v for v in values.values()):
        # The old reader expands it against a per-home environment not ported here.
        raise NotBuilt("hermes profile list (this home's case)")
    return values


def _platform_tokens(tree: Mapping[str, Any] | None) -> dict[str, str] | None:
    if tree is None:
        return None
    gateway = tree["gateway"] if isinstance(tree.get("gateway"), dict) else {}
    tokens = {}
    for section in (tree.get("platforms"), gateway.get("platforms")):
        for pid, block in (section.items() if isinstance(section, dict) else ()):
            token = (block.get("token") or block.get("api_key")) if isinstance(block, dict) else None
            if isinstance(token, str) and token.strip():
                tokens[str(pid)] = token.strip()
    return tokens
