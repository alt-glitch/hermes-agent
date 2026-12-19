"""Fixtures for the comparisons with `main`."""

import os
from pathlib import Path

import psutil
import pytest

# What `main` runs from: its checkout (gateway daemon, supervisor, package worker `pm/worker.py`), its installed
# launcher (the baseline home's venv) and its runtime store (`uv`). `main` leaves some of them running on a home after
# its command answers: the gateway daemon and supervisor by design, and at a load of 50-85 the launcher and the package
# worker still syncing the home's runtime (`uv sync`): test_agent_continuation_vs_main[stop] and
# test_agent_oneshot_vs_main[edit_fixed_later] then failed the run's leak check on main's side.
_MAIN_TREES = ("hermes-baseline", "baseline-home", "main-store", "hermes_cli.main", "hermes_cli/process_supervisor.sh")


def _program(command: list[str]) -> list[str]:
    """What a process runs: its executable and the script or module it was started with, not the arguments it
    was given (a rewrite process whose arguments name main's checkout is still the rewrite's, and still a leak)."""
    program, rest = command[:1], iter(command[1:])
    for argument in rest:
        if argument == "-c":   # inline code: the interpreter alone says what runs
            break
        if argument == "-m":
            program.append(next(rest, ""))
            break
        if not argument.startswith("-"):
            program.append(argument)
            break
    return program


@pytest.fixture(autouse=True)
def _mains_daemons_stopped(request: pytest.FixtureRequest):
    """A comparison that ran `main` on its own home stops what `main` left running there when it ends, so it never
    piles up between tests; anything of the rewrite left running there is still the test's failure (the root
    conftest's check)."""
    root = request.getfixturevalue("tmp_path") if "tmp_path" in request.fixturenames else None
    yield
    if root is None:
        return
    daemons = []
    for process in psutil.process_iter():
        try:
            if process.uids().real != os.getuid():
                continue
            program = _program(process.cmdline())
            home = process.environ().get("HERMES_HOME")
            mains = any(part in path for path in program for part in _MAIN_TREES)
            if home and Path(home).is_relative_to(root) and mains:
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
