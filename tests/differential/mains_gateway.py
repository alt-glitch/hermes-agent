"""`main`'s `hermes -z` hands its turn to a gateway it starts for the profile (`gateway run --idle-exit`), which
stays up after the run and, while it is still starting, spawns helpers of its own (its package-manager worker,
launcher bootstraps). A comparison stops all of it right after `main`'s run, so the next step of the test (and
the conftest's leftover check) sees none of it.

Every process whose HERMES_HOME is *home* or under it is one of these: the run itself has exited. They are
stopped until a scan finds none (a helper spawned during the previous round is caught by the next one).
"""

import os
import time
from collections.abc import Collection
from pathlib import Path

import psutil


def _homed_under(home: Path, keep: Collection[int] = ()) -> list[psutil.Process]:
    found = []
    for process in psutil.process_iter():
        if process.pid == os.getpid() or process.pid in keep:
            continue
        try:
            if process.uids().real != os.getuid():
                continue
            value = process.environ().get("HERMES_HOME")
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        if value and Path(value).is_relative_to(home):
            found.append(process)
    return found


def stop(home: Path, seconds: float = 60.0, keep: Collection[int] = ()) -> None:
    """SIGTERM (then SIGKILL after 10 s) every process homed under *home*, until none is left. *keep*: pids the
    test still needs (a bot main's run started, which the test stops itself)."""
    deadline = time.monotonic() + seconds
    while (alive := _homed_under(home, keep)) and time.monotonic() < deadline:
        for process in alive:
            try:
                process.terminate()
            except psutil.NoSuchProcess:
                continue
        _, stuck = psutil.wait_procs(alive, timeout=10)
        for process in stuck:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                continue
        psutil.wait_procs(stuck, timeout=5)
    left = _homed_under(home, keep)
    assert not left, f"main's processes on {home} would not stop: {[p.pid for p in left]}"
