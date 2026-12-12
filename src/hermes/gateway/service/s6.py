"""The Docker image's private, unprivileged s6-svscan owns the gateway services.

Only the volume persists. Reconstruct the service directories under /run on boot,
folding older per-profile run requests into the shared host. A profile explicitly
configured as standalone has its own process. Registration alone starts nothing.
"""

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

from hermes.core import fs, liveness
from hermes.core.home import Home, ProfileId
from hermes.core.profiles import ownership

SCANDIR = Path("/run/hermes-service")
BIN = Path("/command")
_FINISH = """#!/bin/sh
# Clean stop, invalid invocation or bad configuration: wait for an operator.
case "$1" in 0 | 2 | 78) exit 125 ;; esac
exit 0
"""


def _requested(home: Home) -> bool:
    try:
        state = fs.read_json(home.path / "gateway_state.json", follow_symlinks=False)
    except OSError:
        return False
    if not isinstance(state, dict):
        return False
    if state.get("desired_state") is not None:
        return state["desired_state"] == "running"
    return state.get("gateway_state") in ("running", "draining", "degraded")


def _run_script(profile: ProfileId, *, force: bool = False) -> str:
    # ProfileId is canonical ASCII. The explicit force request belongs only to
    # this ephemeral service, never to the persistent profile config.
    extra = " --force" if force and not profile.is_default else ""
    return ("#!/bin/sh\nexport HERMES_S6_SUPERVISED_CHILD=1\n"
            f"exec /opt/hermes/bin/hermes -p {profile.name} gateway run --no-supervise{extra}\n")


def _register(scan: Path, profile: ProfileId, *, start: bool) -> None:
    slot = scan / f"gateway-{profile.name}"
    # s6 ignores dot-prefixed directories. Publish a complete slot in one rename.
    with tempfile.TemporaryDirectory(dir=scan, prefix=".registration-") as staging:
        path = Path(staging)
        for name, script in (("run", _run_script(profile)), ("finish", _FINISH)):
            (path / name).write_text(script)
            (path / name).chmod(0o700)
        if not start:
            (path / "down").touch()
        path.rename(slot)


def restore(scan: Path, root: Home, environ: Mapping[str, str], *, foreground: ProfileId | None) -> None:
    """Prepare this container's services once, before executing its command."""
    from hermes.gateway.process import fleet, host
    from hermes.gateway.process.serve import load_config, profile_environ

    if not root.profile.is_default or scan.is_symlink() or scan.stat().st_uid != os.geteuid():
        raise ValueError("Unexpected container home or gateway service directory")
    fs.atomic_write(scan / ".root", str(root.path), mode=0o600, follow_symlinks=False)
    local = not ownership.marker(root) and not liveness.changing(root)
    start = local and _requested(root)
    shared_foreground = foreground is not None
    for profile in root.store.profiles():
        home = root.store.home(profile)
        if ownership.marker(home) or liveness.changing(home):
            continue
        run = _requested(home) and not fleet.parked(home)
        if run or profile == foreground:
            tree, _ = load_config(home, profile_environ(home, environ), quiet=True)
            if host.standalone(tree):
                if profile == foreground:
                    shared_foreground = False
                    run = False
            else:
                start |= run
                run = False
        _register(scan, profile, start=run)
    if local:
        _register(scan, root.profile, start=start and not shared_foreground)
    if (scan / ".s6-svscan/control").is_fifo():
        _call("s6-svscanctl", "-a", str(scan))


def managed(home: Home) -> bool:
    """Only the image's scanner serving this specific HERMES_HOME can own these requests."""
    if not sys.platform.startswith("linux") or not (SCANDIR / ".s6-svscan/control").is_fifo():
        return False
    owner = SCANDIR / ".root"
    return (not SCANDIR.is_symlink() and SCANDIR.stat().st_uid == os.geteuid()
            and not owner.is_symlink() and owner.is_file() and owner.read_text() == str(home.root))


def _call(tool: str, *args: str, timeout: int = 5) -> str:
    result = subprocess.run([str(BIN / tool), *args], capture_output=True, text=True, timeout=timeout, check=True)
    return result.stdout.strip()


def active(home: Home) -> bool | None:
    """Query the private scanner's slot without changing its wanted state."""
    slot = SCANDIR / f"gateway-{home.profile.name}"
    if slot.is_symlink() or not slot.is_dir():
        return None
    return int(_call("s6-svstat", "-o", "pid", str(slot))) > 0


def _record(home: Home, up: bool) -> None:
    path = home.path / "gateway_state.json"
    state = fs.read_json(path, follow_symlinks=False)
    if state is fs.MISSING:
        state = {}
    if not isinstance(state, dict):
        raise ValueError("gateway_state.json needs repair")
    if not up:
        state["gateway_state"] = "stopped"
    state["desired_state"] = "running" if up else "stopped"
    fs.write_json(path, state, follow_symlinks=False)


def control(home: Home, action: str, *, force: bool = False) -> int:
    """Control s6's wanted state. Killing only the worker would trigger a relaunch."""
    from hermes.gateway.process.serve import planned_stop

    owner = ownership.ProfileOwner.bind(home.path)
    profile = home.profile
    slot = SCANDIR / f"gateway-{profile.name}"
    try:
        owner.check()
        if not managed(home) or liveness.changing(home):
            raise ValueError("the gateway owner changed")
        if not slot.exists() and action == "start":
            _register(SCANDIR, profile, start=False)
            _call("s6-svscanctl", "-a", str(SCANDIR))
        if slot.is_symlink() or not slot.is_dir():
            raise ValueError("no such s6 registration, run hermes gateway start")
        # A newly published service may still be waiting for its first scan.
        deadline = time.monotonic() + 3
        while True:
            try:
                _call("s6-svok", str(slot))
                break
            except subprocess.CalledProcessError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        owner.check()
        if not profile.is_default:
            fs.atomic_write(slot / "run", _run_script(profile, force=force and action != "stop"), mode=0o700,
                            follow_symlinks=False)
        pid = -1 if action == "start" else int(_call("s6-svstat", "-o", "pid", str(slot)))
        if action == "stop":
            if pid > 0:
                planned_stop(home, pid)
            _call("s6-svc", "-d", str(slot))
            _call("s6-svwait", "-D", "-t", "10000", str(slot), timeout=12)
            owner.check()
            if liveness.gateway(home.path):
                raise ValueError("another gateway is running")
            fs.atomic_write(slot / "down", "", follow_symlinks=False)
        else:
            _call("s6-svc", "-t" if pid > 0 else "-u", str(slot))
            (slot / "down").unlink(missing_ok=True)
        owner.check()
        _record(home, action != "stop")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Could not complete s6 {action} for gateway-{profile.name}: {error}", file=sys.stderr)
        return 1
    return 0
