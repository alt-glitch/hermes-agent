"""Stop one test's gateways, including instances launched from a named profile."""

import contextlib
import os
import signal
import sys
from pathlib import Path

import psutil

from hermes.core import proc
from hermes.core.liveness import gateway


def stop_gateways(directory: Path) -> None:
    if not (directory / "steps.json").is_file():
        raise ValueError("Missing test provider script")
    root = directory.resolve() / "home"
    homes = {root, *(root / "profiles").glob("*")}
    homes = {path for path in homes if path.is_dir() and path.resolve() == path}
    owners = {live.owner for home in homes if (live := gateway(home)) and live.owner}
    stopping = []
    for owner in owners:
        try:
            process = psutil.Process(owner.pid)
            command = process.cmdline()
            home = process.environ().get("HERMES_HOME")
            if not home or Path(home).resolve() not in homes:
                continue
            if "hermes.gateway" in command and "--ensure" in command and proc.send_signal(owner, signal.SIGTERM):
                stopping.append(process)
        except psutil.NoSuchProcess:
            pass
    _, running = psutil.wait_procs(stopping, timeout=10)
    if running:
        raise TimeoutError("Test gateway did not stop")
    _stop_strays(directory.resolve())


def _stop_strays(directory: Path) -> None:
    """Any other process of this user homed in the test's directory: a gateway still starting has no
    liveness record yet, and one handed off to a profile's root may publish it late. Both outlived their
    test for days before this sweep."""
    strays = []
    for process in psutil.process_iter():
        try:
            if process.uids().real != os.getuid():
                continue
            home = process.environ().get("HERMES_HOME")
            if home and Path(home).resolve().is_relative_to(directory):
                process.terminate()
                strays.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    _, running = psutil.wait_procs(strays, timeout=10)
    for process in running:
        with contextlib.suppress(psutil.NoSuchProcess):
            process.kill()


if __name__ == "__main__":
    stop_gateways(Path(sys.argv[1]))
