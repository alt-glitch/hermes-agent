"""What a named profile's gateway commands find and say when one gateway serves every profile.

The root's gateway (launched from the default profile) records the profiles it serves in the
root's `gateway_state.json` (`served_profiles`) and holds each served profile's `gateway.lock`.
A named profile therefore never starts a gateway of its own (unless `--force` or
`gateway.standalone: true` in its config): `run` attaches when the host serves it and is refused
otherwise; `stop`, `start` and `restart` park, unpark and restart it inside the host. The texts
are `main`'s (`hermes_cli/gateway.py:4052-4085`, `gateway/host_attach.py:279-284`,
`hermes_cli/gateway_profile_lifecycle.py:155-223`).
"""

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.home import Home


@dataclass(frozen=True, slots=True)
class Serving:
    pid: int
    launcher: str
    served: tuple[str, ...]

    def line(self) -> str:
        return f"  PID {self.pid} (launched by profile '{self.launcher}'; serves: {', '.join(self.served)})"


def root_home(home: Home) -> Home:
    from hermes.core.home import ProfileId

    return home.store.home(ProfileId.DEFAULT)


def serving(home: Home) -> Serving | None:
    """The root's live gateway and what it serves, or None when none runs."""
    from hermes.core.fs import read_json
    from hermes.core.home import ProfileId
    from hermes.gateway.commands import running

    root = root_home(home)
    owner = running(root)
    if owner is None:
        return None
    state = read_json(root.path / "gateway_state.json", follow_symlinks=False)
    served = state.get("served_profiles") if isinstance(state, dict) else None
    rows = served if isinstance(served, list) else []
    names = (name for name in rows if isinstance(name, str) and ProfileId.entry(name))
    return Serving(owner.pid, "default", tuple(dict.fromkeys(names)) or ("default",))


def attach_text(name: str, host: Serving) -> str:
    return (f"✓ The host gateway already serves profile '{name}' — nothing to start.\n{host.line()}\n"
            "  One gateway per host serves every profile; manage it with `hermes -p default gateway restart`.\n")


def standalone_pending(home: Home) -> str:
    return (f"The host gateway still serves profile '{home.profile.name}'. The standalone setting is pending. "
            "Wait for the host gateway to rescan (up to 30 seconds) before starting this profile's gateway.")


def refusal(home: Home, host: Serving | None, verb: str = "install") -> str:
    name = home.profile.name
    if host is not None and name in host.served:
        head = f"✗ The host gateway already serves profile '{name}'.\n{host.line()}\n"
        manage = "  Manage the host gateway instead:\n\n    hermes -p default gateway restart\n"
    else:
        head = (f"✗ Profile '{name}' does not get a gateway of its own.\n"
                "  Exactly one gateway per host is the inbound process for every\n"
                "  profile. Starting a separate gateway for this profile would\n"
                "  double-bind its platforms (two pollers on one bot token, port\n"
                "  conflicts).\n")
        manage = ("  Install or start the host gateway from the default profile; it serves this one too:\n\n"
                  "    hermes gateway install\n\n"
                  "  Or fold an existing per-profile fleet onto one host gateway:\n\n"
                  "    hermes gateway migrate --multiplex\n")
    return (f"{head}\n{manage}\n"
            "  A separate per-profile gateway (for a fleet split across UNIX users or a\n"
            f"  HERMES_HOME outside profiles/) needs --force:  hermes -p {name} gateway {verb} --force\n\n"
            "  Temporary compatibility path while multiplexing gaps are closed: set\n"
            f"  gateway.standalone: true in {home.path / 'config.yaml'},\n"
            "  then wait for the host gateway to rescan (<=30s) or send its rescan-profiles control verb.\n"
            "  (gateway.standalone is a temporary compatibility shim while multiplexing gaps are fixed; it will be "
            "removed once they are — plan to fold this profile with `hermes gateway migrate --multiplex`.)\n")


def forced_reason(name: str) -> str:
    return (f"profile '{name}' launched the gateway, and only the default profile runs the multiplexer (start it "
            "with `hermes gateway run` from the default profile to serve every profile)")


STANDALONE_REASON = "this profile is standalone (gateway.standalone: true); it serves only itself"


def park(home: Home) -> str:
    """`hermes -p <name> gateway stop` while the host runs: the host stops serving the profile."""
    (home.path / "gateway.parked").write_text("")
    name = home.profile.name
    if _until(home, served=False):
        return (f"Profile '{name}' parked; its bots and cron are stopped. Start again with: "
                f"hermes -p {name} gateway start")
    return (f"Profile '{name}' parked, but immediate stop was not confirmed: the host has not dropped it yet.\n"
            "The host drops it on its next rescan (within 30s).")


def unpark(home: Home) -> str:
    (home.path / "gateway.parked").unlink(missing_ok=True)
    name = home.profile.name
    return (f"Profile '{name}' served by the host gateway." if _until(home, served=True) else
            f"Profile '{name}' unparked, but serving was not confirmed yet; the host serves it on its next rescan "
            "(within 30s).")


def restart_profile(home: Home) -> str:
    marker = home.path / "gateway.restart"
    marker.write_text(str(time.time()))
    name = home.profile.name
    before = time.monotonic()
    while time.monotonic() - before < 15:
        time.sleep(0.2)
        held = _lock_owner_since(home)
        if held is not None and held >= marker.stat().st_mtime - 0.01:
            return f"Profile '{name}' restarted by the host gateway."
    return f"Profile '{name}' restart requested; the host restarts it on its next rescan (within 30s)."


def parked(home: Home) -> bool:
    return (home.path / "gateway.parked").exists()


def _until(home: Home, *, served: bool, wait: float = 15.0) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        host = serving(home)
        if host is not None and (home.profile.name in host.served) == served:
            return True
        time.sleep(0.2)
    return False


def _lock_owner_since(home: Home) -> float | None:
    """When the profile's gateway lock was last taken (the host re-serving it writes it anew)."""
    try:
        return (home.path / "gateway.lock").stat().st_mtime
    except OSError:
        return None
