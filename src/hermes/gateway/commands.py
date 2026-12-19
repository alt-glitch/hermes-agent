"""The `hermes gateway ...` commands this package answers; the cli table's rows name these.

- `run`: the gateway in the foreground (`process.serve.run`); exits 0, 1, 75 or 78.
- `status`: whether this profile's gateway runs, from its lock and state file.
- `stop`: signal this profile's running gateway to stop (SIGTERM) and wait for it.

One gateway, launched from the default profile, serves every profile of the root (`process.host`). From
a named profile `run`, `start`, `restart` and `install` therefore attach to it or are refused (exit
78) unless `--force`; `stop`, `start` and `restart` park, unpark and restart that profile inside
the host (`process.fleet`).
"""

import json
import os
import sys
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core.config.store import Unreadable
from hermes.core.platform import is_termux, managed_system
from hermes.core.profiles.ownership import marker
from hermes.gateway.process.startup_watchdog import StartupWatchdog
from hermes.gateway.service import legacy, login, systemd

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.core.proc import ProcessId
    from hermes.gateway.process.serve import Upgrade


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> Any: ...


def run(ctx: Invocation, upgrade: Upgrade | None = None) -> int:
    """`hermes gateway run`; *upgrade*: how a served profile's config.yaml is brought to this build's schema."""
    # Armed before the gateway is imported: a deadlock while importing or claiming is in scope. Whatever way this
    # returns, it stands down: a run that never reached the event loop (refused, parked under s6) must not leave
    # a thread that later ends the process.
    startup = StartupWatchdog.arm(ctx.home.path, ctx.environ)
    try:
        return _run(ctx, upgrade, startup)
    finally:
        if startup is not None:
            startup.disarm()


def _run(ctx: Invocation, upgrade: Upgrade | None, startup: StartupWatchdog | None) -> int:
    from hermes.gateway.process.serve import Options
    from hermes.gateway.process.serve import run as serve
    from hermes.gateway.service import s6

    args = ctx.args
    foreground = (getattr(args, "no_supervise", False) or getattr(args, "force", False)
                  or getattr(args, "external_supervisor", False) or ctx.environ.get("HERMES_S6_SUPERVISED_CHILD")
                  or ctx.environ.get("HERMES_GATEWAY_NO_SUPERVISE", "").lower() in ("1", "true", "yes"))
    if not foreground and s6.managed(ctx.home):
        if startup is not None:
            startup.disarm()   # this process only parks: s6 runs the gateway
        result = start(ctx)
        if result:
            return result
        print("Gateway running under s6 supervision. Use --no-supervise to run in the foreground.", file=sys.stderr)
        os.execl("/usr/bin/sleep", "sleep", "infinity")
    options = Options(replace=bool(getattr(args, "replace", False)), verbosity=int(getattr(args, "verbose", 0) or 0),
                      quiet=bool(getattr(args, "quiet", False)), force=bool(getattr(args, "force", False)),
                      upgrade=upgrade)
    return serve(ctx.home, ctx.environ, options, startup=startup)


def running(home: Home) -> ProcessId | None:
    """The live gateway of *home*: the kernel's one answer (`hermes.core.liveness.gateway`: a lock
    its live process holds, `main`'s or this build's; the look takes nothing and writes nothing)."""
    from hermes.core.liveness import gateway
    from hermes.core.proc import ProcessId

    found = gateway(home.path)
    if found is None:
        return None
    if found.owner is not None:
        return found.owner
    return ProcessId.read(found.pid) if found.pid is not None else None


def _hosted(home: Home) -> Any:
    """The root's gateway when it serves this named profile (None for the default profile)."""
    if home.profile.is_default:
        return None
    from hermes.gateway.process import fleet

    host = fleet.serving(home)
    return host if host is not None and home.profile.name in host.served else None


def _refuse(ctx: Invocation, verb: str) -> int | None:
    """A named profile asking for a gateway of its own: refused (78) unless `--force` or
    `gateway.standalone: true`; None when it may go ahead."""
    if ctx.home.profile.is_default or getattr(ctx.args, "force", False):
        return None
    from hermes.gateway.process import fleet
    from hermes.gateway.process import host as _host
    from hermes.gateway.process.serve import load_config, profile_environ

    tree, _user = load_config(ctx.home, profile_environ(ctx.home, ctx.environ), quiet=True)
    if _host.standalone(tree):
        if _hosted(ctx.home) is not None:
            print(fleet.standalone_pending(ctx.home), file=sys.stderr)
            return 78
        return None
    sys.stdout.write(fleet.refusal(ctx.home, fleet.serving(ctx.home), verb))
    return 78


def _ingress(home: Home, environ: Mapping[str, str], served: list[str], *, only: str | None = None) -> str:
    """`main`'s "Inbound callback URLs on the shared listener" block: each other served profile's
    API routes on the launch profile's listener."""
    from hermes.core.home import ProfileId
    from hermes.gateway.api.openai import ApiSettings
    from hermes.gateway.process.serve import load_config, profile_environ

    root = home.store.home(ProfileId.DEFAULT)
    tree, _user = load_config(root, profile_environ(root, environ), quiet=True)
    launch = ApiSettings.parse(tree, profile_environ(root, environ))
    lines = []
    for name in served:
        if name == "default" or (only is not None and name != only):
            continue
        own = root.store.home(ProfileId.parse(name))
        own_env = profile_environ(own, environ)
        if ApiSettings.parse(load_config(own, own_env, quiet=True)[0], own_env, profile=name) is None:
            continue
        host, port = (launch.host, launch.port) if launch is not None else ("127.0.0.1", 8642)
        label = "api_server" if only else f"{name}/api_server"
        lines.append(f"  {label}: http://{host}:{port}/p/{name}/v1")
    return "\nInbound callback URLs on the shared listener:\n" + "\n".join(lines) + "\n" if lines else ""


def status(ctx: Invocation) -> int:
    from hermes.gateway.process import fleet

    home = ctx.home
    if not home.profile.is_default:
        host = fleet.serving(home)
        if host is not None and fleet.parked(home):
            sys.stdout.write(f"Profile '{home.profile.name}': parked (hermes -p {home.profile.name} gateway start)\n")
            return 0
        if host is not None and home.profile.name in host.served:
            others = "".join(f"  ✓ {name:<16} — PID {host.pid}\n" for name in host.served if name != home.profile.name)
            sys.stdout.write("✓ Gateway is running via the default-profile multiplexer\n"
                             "  Manage it from the default profile: hermes gateway status\n"
                             + _ingress(home, ctx.environ, list(host.served), only=home.profile.name)
                             + (f"\nOther profiles:\n{others}" if others else ""))
            return 0
    owner = running(ctx.home)
    if owner is None:
        sys.stdout.write("✗ Gateway is not running\n" + _health(home) + "\nTo start:\n"
                         "  hermes gateway run      # Run in foreground\n"
                         "  tmux new -s hermes 'hermes gateway run'         # persistent via tmux\n"
                         "  nohup hermes gateway run > ~/.hermes/logs/gateway.log 2>&1 &  # background\n")
        return 0
    sys.stdout.write(f"✓ Gateway is running (PID: {owner.pid})\n  (Running manually, not as a system service)\n"
                     + _cron_line(home) + _health(home))
    if home.profile.is_default:
        host = fleet.serving(home)
        if host is not None:
            sys.stdout.write(_ingress(home, ctx.environ, list(host.served)))
    return 0


def _cron_line(home: Home) -> str:
    """Whose cron jobs this gateway runs (jobs run only while a gateway serves the profile)."""
    from hermes.core.fs import read_json

    state = read_json(home.path / "gateway_state.json")
    cron = state.get("cron") if isinstance(state, dict) else None
    if not isinstance(cron, dict) or not cron:
        return ""
    running = [name for name, what in cron.items() if what in ("running", "starting")]
    lines = [f"  Cron jobs: run here for {', '.join(running)}\n"] if running else []
    lines += [f"  ⚠ Cron for {name}: {what}\n" for name, what in cron.items() if what not in ("running", "starting")]
    return "".join(lines)


_STALE_AFTER = 120  # seconds without a re-stamp before a live-claiming record is old (main's TTL)


def _health(home: Home) -> str:
    """main's "Recent gateway health" from the last `gateway_state.json` any gateway of this home wrote:
    platforms that failed for good, a record that still claims a live gateway whose process is gone (an
    ungraceful exit), a wedged heartbeat, and why the last start or stop ended. Read only."""
    from hermes.core.fs import read_json

    state = read_json(home.path / "gateway_state.json")
    if not isinstance(state, dict) or not state:
        return ""
    phase, reason = state.get("gateway_state"), state.get("exit_reason")
    platforms = state.get("platforms") if isinstance(state.get("platforms"), dict) else {}
    lines = [f"⚠ {name}: {info.get('error_message') or 'unknown error'}" for name, info in platforms.items()
             if isinstance(info, dict) and info.get("state") == "fatal"]
    age = _age(state.get("updated_at"))
    if phase in ("running", "degraded", "starting", "draining") and (age is None or age > _STALE_AFTER):
        if not _record_live(state):
            lines.append(f"⚠ Stale gateway_state.json: recorded state '{phase}' but the recorded process is gone "
                         "(likely an ungraceful shutdown)")
            return _health_block(lines)
        if phase != "draining" and age is not None:
            lines.append(f"⚠ Gateway heartbeat stale: housekeeping has not refreshed gateway_state.json for {age} s "
                         f"(event loop or housekeeping wedged; pid {state.get('pid')} alive) — restart the gateway")
    if phase == "startup_failed" and reason:
        lines.append(f"⚠ Last startup issue: {reason}")
    elif phase == "stopped" and reason:
        lines.append(f"⚠ Last shutdown reason: {reason}")
    elif phase == "draining":
        action = "restart" if state.get("restart_requested") else "shutdown"
        active = state.get("active_agents")
        lines.append(f"⏳ Gateway draining for {action} ({active if isinstance(active, int) and active > 0 else 0} "
                     "active agent(s))")
    return _health_block(lines)


def _health_block(lines: list[str]) -> str:
    return "".join(["\nRecent gateway health:\n", *(f"  {line}\n" for line in lines)]) if lines else ""


def _age(stamp: object) -> int | None:
    import datetime

    try:
        when = datetime.datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.UTC)
    return max(0, int((datetime.datetime.now(datetime.UTC) - when).total_seconds()))


def _record_live(state: dict[str, Any]) -> bool:
    """The record's pid runs now and started when the record says (a reused pid is not it)."""
    from hermes.core.proc import ProcessId

    try:
        live = ProcessId.read(int(state["pid"]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    start = state.get("start_time")
    return live is not None and (start is None or live.start_ticks is None or start == live.start_ticks)


def stop(ctx: Invocation) -> int:
    import signal

    from hermes.core.proc import send_signal
    from hermes.gateway.service.systemd import active, control, installed

    if _hosted(ctx.home) is not None:
        from hermes.gateway.process import fleet

        print(fleet.park(ctx.home))
        return 0

    from hermes.gateway.service import s6

    if s6.managed(ctx.home):
        return s6.control(ctx.home, "stop")
    if installed(ctx.home, ctx.environ) and active(ctx.home, ctx.environ):
        result = control(ctx.home, ctx.environ, "stop")  # else the service manager revives it
        sys.stdout.write("✓ Stopped gateway for this profile\n" if result.returncode == 0 else
                         f"✗ Could not stop the gateway service: {result.stderr.strip()}\n")
        return 0 if result.returncode == 0 else 1
    owner = running(ctx.home)
    if owner is None:
        sys.stdout.write("✗ No gateway running for this profile\n")
        return 0
    from hermes.gateway.process.serve import planned_stop

    planned_stop(ctx.home, owner.pid)
    send_signal(owner, signal.SIGTERM)
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline and running(ctx.home) is not None:
        time.sleep(0.1)
    if running(ctx.home) is not None:
        sys.stdout.write(f"✗ Gateway (PID {owner.pid}) did not stop\n")
        return 1
    sys.stdout.write("✓ Stopped gateway for this profile\n")
    return 0


# --- `hermes pairing` ------------------------------------------------------------------------------


def pairing(ctx: Invocation) -> int:
    from hermes.gateway.pairing import LockedOut, PairingStore

    store = PairingStore(ctx.home.path)
    action = getattr(ctx.args, "pairing_action", None)
    if action == "list":
        _pairing_list(store)
    elif action == "approve":
        platform, code = str(ctx.args.platform).lower().strip(), str(ctx.args.code).strip()
        try:
            approved = store.approve(platform, code)
        except LockedOut as locked:
            minutes = max(0, int(locked.until - time.time())) // 60
            print(f"\n  Platform '{platform}' is locked out after too many failed approval attempts.")
            print(f"  Lockout clears in ~{minutes} minute(s).")
            print(f"  To reset sooner, delete the '_lockout:{platform}' entry from "
                  "~/.hermes/platforms/pairing/_rate_limits.json\n")
            return 0
        if approved is None:
            print(f"\n  Pairing request or code '{code}' not found or expired for platform '{platform}'.")
            print("  Run 'hermes pairing list' to see pending requests.\n")
            return 0
        _allow(ctx.home, platform, approved.user_id)
        shown = f"{approved.user_name} ({approved.user_id})" if approved.user_name else approved.user_id
        print(f"\n  Approved! User {shown} on {platform} can now use the bot~")
        print("  They'll be recognized automatically on their next message.\n")
    elif action == "revoke":
        platform, user = str(ctx.args.platform).lower().strip(), str(ctx.args.user_id)
        if store.revoke(platform, user):
            _allow(ctx.home, platform, user, remove=True)
            print(f"\n  Revoked access for user {user} on {platform}.\n")
        else:
            print(f"\n  User {user} not found in approved list for {platform}.\n")
    elif action == "clear-pending":
        count = store.clear_pending()
        print(f"\n  Cleared {count} pending pairing request(s).\n" if count else "\n  No pending requests to clear.\n")
    else:
        print("Usage: hermes pairing {list|approve|revoke|clear-pending}")
        print("Run 'hermes pairing --help' for details.")
    return 0


def _pairing_list(store: Any) -> None:
    now = time.time()
    pending = [(name, p) for name in store.platforms() for p in store.pending(name)]
    approved = [(name, a) for name in store.platforms() for a in store.approved(name)]
    if not pending and not approved:
        print("No pairing data found. No one has tried to pair yet~")
        return
    if pending:
        print(f"\n  Pending Pairing Requests ({len(pending)}):")
        print(f"  {'Platform':<12} {'Request ID':<18} {'User ID':<20} {'Name':<20} {'Age'}")
        print(f"  {'--------':<12} {'----------':<18} {'-------':<20} {'----':<20} {'---'}")
        for name, p in pending:
            print(f"  {name:<12} {p.request:<18} {p.user_id:<20} {(p.user_name or ''):<20} "
                  f"{int(now - p.created_at) // 60}m ago")
        print("\n  Approve with: hermes pairing approve <platform> <request-id>")
        print("  The code the bot DM'd the user also works if they relay it.")
    else:
        print("\n  No pending pairing requests.")
    if approved:
        print(f"\n  Approved Users ({len(approved)}):")
        print(f"  {'Platform':<12} {'User ID':<20} {'Name':<20}")
        print(f"  {'--------':<12} {'-------':<20} {'----':<20}")
        for name, a in approved:
            print(f"  {name:<12} {a.user_id:<20} {(a.user_name or ''):<20}")
    else:
        print("\n  No approved users.")
    print()


def _allow(home: Home, platform: str, user: str, *, remove: bool = False) -> None:
    """Keep `<P>_ALLOWED_USERS` in `.env` in step, as `main` does: only a list that exists and is
    not `*` is edited."""
    from hermes.core.config.store import ConfigStore
    from hermes.gateway.platforms import BY_NAME

    spec = BY_NAME.get(platform)
    if spec is None:
        return
    name = f"{spec.env_prefix}_ALLOWED_USERS"

    def change(env: Any) -> None:
        current = env.get(name)
        if current is None or "*" in current:
            return
        users = [u.strip() for u in current.split(",") if u.strip()]
        if remove:
            users = [u for u in users if u != user]
        elif user not in users:
            users.append(user)
        env.set(name, ",".join(users))

    ConfigStore(home.path).update_env(change)


# --- the service ----------------------------------------------------------------------------------


def _runs_elsewhere(home: Home) -> bool:
    if owner := marker(home):
        print(owner.message(), file=sys.stderr)
        return True
    return False


def _managed(ctx: Invocation, action: str) -> bool:
    """A package manager owns this install: say so (as `main`'s `managed_error`) and change nothing."""
    if not (system := managed_system(ctx.home, ctx.environ)):
        return False
    print(f"Cannot {action}: this Hermes installation is managed by {system}.\n"
          "Use your package manager to upgrade or reinstall Hermes.", file=sys.stderr)
    return True


def _login_on(ctx: Invocation, warning: str, *, system: bool | None = None) -> bool | None:
    """Whether start at login is on now; None (after a warning) when the service manager cannot say."""
    found = None if is_termux(ctx.environ) else login.backend(ctx.environ)
    try:
        return login.enabled(ctx.home, ctx.environ, found, system=system)
    except login.ProbeFailed as error:
        print(f"⚠ {warning} ({error})")
        return None


def _decline_install(ctx: Invocation) -> int:
    """`gateway install --decline`: record the opt-out and install nothing; say whether a service installed
    earlier still starts at login."""
    if _managed(ctx, "configure gateway service"):
        return 0
    login.record(ctx.home, "decline")
    still_on = _login_on(ctx, "Gateway service choice saved as declined, but could not confirm whether an "
                              "existing login service is still enabled")
    if still_on is True:
        print("✓ Gateway service choice saved as declined; your existing login service stays on "
              "(turn it off with: hermes gateway uninstall --keep-running).")
    elif still_on is False:
        print("✓ Gateway service declined. Install it any time: hermes gateway install")
    return 0


def install(ctx: Invocation) -> int:
    if getattr(ctx.args, "decline", False):
        return _decline_install(ctx)
    if _runs_elsewhere(ctx.home):
        return 78
    refused = _refuse(ctx, "install")
    if refused is not None:
        return refused
    args = ctx.args
    start_on_login = getattr(args, "start_on_login", None)
    code = systemd.install(ctx.home, ctx.environ, force=bool(getattr(args, "force", False)),
                      start_now=getattr(args, "start_now", None), start_on_login=start_on_login,
                      if_missing=bool(getattr(args, "if_missing", False)))
    # The choice is recorded once a service is there (the manager the install just used: no second probe);
    # asked for start at login, only once it is really on.
    if login.installed(ctx.home, ctx.environ, systemd.manager()) and (
            start_on_login is not True
            or _login_on(ctx, "Could not confirm start-at-login state; gateway service choice was not recorded")):
        login.record(ctx.home, "install")
    return code


def _login_off(ctx: Invocation) -> int:
    """`uninstall --keep-running`: start at login goes, a running gateway keeps running."""
    systemd.disable_login(ctx.home, ctx.environ)
    still_on = _login_on(ctx, "Could not confirm start-at-login state after disabling",
                         system=False if login.backend(ctx.environ) == "systemd" else None)
    if still_on is True:
        print("✗ Could not turn off start at login; the gateway service is still enabled.")
        return 1
    if still_on is False:
        print("✓ Start at login is off. A running gateway keeps running until it stops.")
    return 0


def uninstall(ctx: Invocation) -> int:
    """`gateway uninstall`; `--keep-running` turns off start at login only; `--decline` then records that the
    person does not want the service, once start at login is really off."""
    decline = bool(getattr(ctx.args, "decline", False))
    if getattr(ctx.args, "keep_running", False):
        if _managed(ctx, "uninstall gateway service"):
            return 0
        code = _login_off(ctx)
        if code == 0 and decline:
            login.record(ctx.home, "decline")
        return code
    code = systemd.uninstall(ctx.home, ctx.environ)
    if decline and not managed_system(ctx.home, ctx.environ):
        # Never record an opt-out the host does not honour.
        if _login_on(ctx, "Could not confirm start-at-login state after uninstall") is True:
            print("✗ Start at login is still on; the gateway service choice was not saved.")
            return 1
        login.record(ctx.home, "decline")
    return code


def migrate_legacy(ctx: Invocation) -> int:
    """`gateway migrate-legacy [--dry-run] [-y]`: remove the pre-rename `hermes.service` units."""
    if login.backend(ctx.environ) is None and sys.platform != "darwin":
        print("Legacy unit migration only applies to systemd-based Linux hosts.")
        return 0
    legacy.remove(ctx.environ, ask=not getattr(ctx.args, "yes", False), dry_run=getattr(ctx.args, "dry_run", False))
    return 0


def unit_installed(home: Home, environ: Mapping[str, str]) -> bool:
    """This profile's systemd user unit, or the host gateway's `hermes-gateway.service`, is installed: what
    `hermes doctor`'s linger row is about (`main`'s `_check_gateway_service_linger`: the host gateway runs under
    the default profile's unit, so a served profile checks it too)."""
    host = systemd.user_units(environ) / "hermes-gateway.service"
    return systemd.unit_path(home, environ).exists() or host.exists()


def service_status(ctx: Invocation) -> int:
    """`gateway service-status [--json]`: one JSON line on stdout, read-only; a probe that failed reports
    `reason: error` and exits 1 (the desktop then offers Retry instead of a false "off")."""
    try:
        payload, code = login.status(ctx.home, ctx.environ), 0
    except (login.ProbeFailed, Unreadable, OSError, ValueError) as error:
        # A config.yaml that does not parse: the parser's words, as main's loader raises them.
        print(f"gateway service-status: {error.error if isinstance(error, Unreadable) else error}", file=sys.stderr)
        payload, code = dict(login.UNKNOWN), 1
    print(json.dumps(payload, separators=(",", ":"), sort_keys=True))
    return code


def start(ctx: Invocation) -> int:
    from hermes.gateway.process import fleet
    from hermes.gateway.service.systemd import control, installed

    if _runs_elsewhere(ctx.home):
        return 78
    if not ctx.home.profile.is_default and fleet.parked(ctx.home) and fleet.serving(ctx.home) is not None:
        print(fleet.unpark(ctx.home))
        return 0
    from hermes.gateway.service import s6

    if s6.managed(ctx.home):
        refused = _refuse(ctx, "start")
        if refused is not None:
            return refused
        return s6.control(ctx.home, "start", force=getattr(ctx.args, "force", False))
    if not installed(ctx.home, ctx.environ) or _hosted(ctx.home) is not None:
        refused = _refuse(ctx, "start")
        if refused is not None:
            return refused
    if not installed(ctx.home, ctx.environ):
        print("✗ Gateway service is not installed\n  Run: hermes gateway install")
        return 1
    result = control(ctx.home, ctx.environ, "start")
    if result.returncode != 0:
        print(f"✗ Could not start the gateway service: {result.stderr.strip()}")
        return 1
    print("✓ Service started")
    return 0


def restart(ctx: Invocation) -> int:
    """With a service: its manager restarts it. Without one: stop the gateway that runs, then run one
    here in the foreground, as `main` does (`--detach`: start it in the background instead)."""
    from hermes.gateway.process import fleet
    from hermes.gateway.service.systemd import control, installed

    if _runs_elsewhere(ctx.home):
        return 78
    if _hosted(ctx.home) is not None and not getattr(ctx.args, "force", False):
        print(fleet.unpark(ctx.home) if fleet.parked(ctx.home) else fleet.restart_profile(ctx.home))
        return 0
    from hermes.gateway.service import s6

    if s6.managed(ctx.home):
        refused = _refuse(ctx, "restart")
        if refused is not None:
            return refused
        return s6.control(ctx.home, "restart", force=getattr(ctx.args, "force", False))
    if not installed(ctx.home, ctx.environ):
        refused = _refuse(ctx, "restart")
        if refused is not None:
            return refused
    if installed(ctx.home, ctx.environ):
        result = control(ctx.home, ctx.environ, "restart")
        print("✓ Service restarted" if result.returncode == 0 else
              f"✗ Could not restart the gateway service: {result.stderr.strip()}")
        return 0 if result.returncode == 0 else 1
    from hermes.gateway.ondemand import StartOutcome, legacy_holder, restart_running

    if getattr(ctx.args, "detach", False):   # in the background; a gateway `main` started is replaced too
        done = restart_running(ctx.home, ctx.environ, interrupt=bool(getattr(ctx.args, "interrupt", False)))
        if done.outcome is StartOutcome.NOT_RUNNING:
            from hermes.rpc.commands import gateway_ensure

            return gateway_ensure(ctx)
        print("\n".join(done.lines))
        # 75 (EX_TEMPFAIL): arranged, not yet done; the gateway restarts once its live work finishes
        return 0 if done.running else 75 if done.outcome is StartOutcome.PENDING else 1
    if running(ctx.home) is not None:
        stop(ctx)
    if legacy_holder(ctx.home) is not None:
        args = ctx.args
        args.replace = True   # `main`'s gateway, which `stop` cannot see: the run below replaces it
    print("Starting gateway...")
    return run(ctx)


def gateways(ctx: Invocation) -> int:
    """`hermes gateway list`: each profile of this root and whether its gateway runs."""
    from hermes.core.home import ProfileId

    store = ctx.home.store
    names = [ProfileId.DEFAULT, *[p for p in store.profiles() if not p.is_default]]
    print("Gateways:")
    for profile in names:
        home = store.home(profile)
        owner = running(home)
        label = f"{profile}{' (current)' if profile == ctx.home.profile else ''}"
        print(f"  {'✓' if owner else '✗'} {label:<24} — {f'PID {owner.pid}' if owner else 'not running'}")
    return 0
