"""The `hermes gateway ...` commands this package answers; the cli table's rows name these.

- `run`: the gateway in the foreground (`_serve.run`); exits 0, 1, 75 or 78.
- `status`: whether this profile's gateway runs, from its lock and state file.
- `stop`: signal this profile's running gateway to stop (SIGTERM) and wait for it.
"""
from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home
    from hermes.core.proc import ProcessId


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> Any: ...


def run(ctx: Invocation) -> int:
    from hermes.gateway._serve import Options
    from hermes.gateway._serve import run as serve

    args = ctx.args
    options = Options(replace=bool(getattr(args, "replace", False)), verbosity=int(getattr(args, "verbose", 0) or 0),
                      quiet=bool(getattr(args, "quiet", False)))
    return serve(ctx.home, ctx.environ, options)


def running(home: Home) -> ProcessId | None:
    """The live gateway of *home*, judged by its lock (never by a pid file alone)."""
    from hermes.core.proc import Lease, acquire

    held = acquire(home.path / "gateway.lock", timeout=5)
    if isinstance(held, Lease):
        held.release()
        return None
    return held.record.owner if held.record is not None else None


def status(ctx: Invocation) -> int:
    owner = running(ctx.home)
    if owner is None:
        sys.stdout.write("✗ Gateway is not running\n\nTo start:\n"
                         "  hermes gateway run      # Run in foreground\n"
                         "  tmux new -s hermes 'hermes gateway run'         # persistent via tmux\n"
                         "  nohup hermes gateway run > ~/.hermes/logs/gateway.log 2>&1 &  # background\n")
        return 0
    sys.stdout.write(f"✓ Gateway is running (PID: {owner.pid})\n  (Running manually, not as a system service)\n")
    return 0


def stop(ctx: Invocation) -> int:
    import signal

    from hermes.core.proc import send_signal
    from hermes.gateway._service import active, installed, systemctl, unit_name

    if installed(ctx.home, ctx.environ) and active(ctx.home, ctx.environ):
        result = systemctl(ctx.environ, "stop", unit_name(ctx.home, ctx.environ))  # else Restart=always revives it
        sys.stdout.write("✓ Stopped gateway for this profile\n" if result.returncode == 0 else
                         f"✗ Could not stop the gateway service: {result.stderr.strip()}\n")
        return 0 if result.returncode == 0 else 1
    owner = running(ctx.home)
    if owner is None:
        sys.stdout.write("✗ No gateway running for this profile\n")
        return 0
    from hermes.gateway._serve import planned_stop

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


def install(ctx: Invocation) -> int:
    from hermes.gateway._service import install as do_install

    args = ctx.args
    return do_install(ctx.home, ctx.environ, force=bool(getattr(args, "force", False)),
                      start_now=getattr(args, "start_now", None), start_on_login=getattr(args, "start_on_login", None),
                      if_missing=bool(getattr(args, "if_missing", False)))


def uninstall(ctx: Invocation) -> int:
    from hermes.gateway._service import uninstall as do_uninstall

    return do_uninstall(ctx.home, ctx.environ, keep_running=bool(getattr(ctx.args, "keep_running", False)))


def start(ctx: Invocation) -> int:
    from hermes.gateway._service import installed, systemctl, unit_name

    if not installed(ctx.home, ctx.environ):
        print("✗ Gateway service is not installed\n  Run: hermes gateway install")
        return 1
    result = systemctl(ctx.environ, "start", unit_name(ctx.home, ctx.environ))
    if result.returncode != 0:
        print(f"✗ Could not start the gateway service: {result.stderr.strip()}")
        return 1
    print("✓ Service started")
    return 0


def restart(ctx: Invocation) -> int:
    """With a service: `systemctl restart`. Without one: stop the gateway that runs, then run one
    here in the foreground, as `main` does (`--detach`: start it in the background instead)."""
    from hermes.gateway._service import installed, systemctl, unit_name

    if installed(ctx.home, ctx.environ):
        result = systemctl(ctx.environ, "restart", unit_name(ctx.home, ctx.environ))
        print("✓ Service restarted" if result.returncode == 0 else
              f"✗ Could not restart the gateway service: {result.stderr.strip()}")
        return 0 if result.returncode == 0 else 1
    if running(ctx.home) is not None:
        stop(ctx)
    if getattr(ctx.args, "detach", False):
        from hermes.rpc.commands import gateway_ensure

        return gateway_ensure(ctx)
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
