"""Fixtures for the comparisons with `main`."""

import os
from pathlib import Path

import psutil
import pytest

# `main`'s gateway daemon and supervisor, and its package worker (`pm/worker.py`), which syncs a home's runtime in
# the background (`uv sync`) after `main` first runs there: at a load of 70-85 it was still syncing when the test
# ended (test_agent_continuation_vs_main[stop], two coverage runs), and the run's leak check failed on main's side.
_MAIN_DAEMONS = ("hermes_cli.main", "hermes_cli/process_supervisor.sh", "hermes-baseline/pm/worker.py")


@pytest.fixture(autouse=True)
def _mains_daemons_stopped(request: pytest.FixtureRequest):
    """`main` starts its gateway daemon (and that daemon's process supervisor) and its package worker for a home
    it runs in, by design, and leaves them to idle out or finish later. A comparison that ran `main` on its own
    home stops those when it ends, so they never pile up between tests; anything else left running there is still
    the test's failure (the root conftest's check)."""
    root = request.getfixturevalue("tmp_path") if "tmp_path" in request.fixturenames else None
    yield
    if root is None:
        return
    daemons = []
    for process in psutil.process_iter():
        try:
            if process.uids().real != os.getuid():
                continue
            command = " ".join(process.cmdline())
            home = process.environ().get("HERMES_HOME")
            if home and Path(home).is_relative_to(root) and any(part in command for part in _MAIN_DAEMONS):
                daemons += [process, *process.children(recursive=True)]   # its MCP servers, its tools
                process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    try:
        _, alive = psutil.wait_procs(daemons, timeout=10)
    except OSError:
        # One of them already exited and its pid now names a thread elsewhere (a busy host reuses pids fast):
        # pidfd_open refuses it with EINVAL. Whatever is still the same process is ended below.
        alive = [process for process in daemons if process.is_running()]
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            continue
