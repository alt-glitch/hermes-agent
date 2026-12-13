"""Markers every test kind may use.

- `platforms(*names)`: run only on hosts named here: `linux`, `macos`, `windows`, or `posix`.
- `spawns_gateway_lookalike`: the test runs a process that looks like a gateway to a process scan.
"""

import os
import shutil
import ssl
import sys
import tempfile
from pathlib import Path

import psutil
import pytest
import truststore

from hermes.core import tls

_HOST = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "platforms(*names): run only on these hosts (linux, macos, windows, posix)")
    config.addinivalue_line("markers", "spawns_gateway_lookalike: runs a process a gateway scan would match")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        for mark in item.iter_markers("platforms"):
            allowed = set(mark.args)
            if _HOST not in allowed and not ("posix" in allowed and _HOST != "windows"):
                item.add_marker(pytest.mark.skip(reason=f"runs only on {', '.join(sorted(allowed))}"))


@pytest.fixture(autouse=True)
def _process_home_unpinned():
    """An entry point pins the home its process serves. A test that runs one in-process must not
    leave that pin for the next test, which would then read the wrong home."""
    yield
    from hermes.core import home

    home.set_process_home(None)


@pytest.fixture(scope="session", autouse=True)
def _scratch_under_the_run(tmp_path_factory: pytest.TempPathFactory):
    """`tempfile.mkdtemp()` and its kin, called inside a test, land under this run's own directory and
    are removed with it. A property test that makes a directory per example otherwise leaves tens of
    thousands in the machine's temp directory (235,060 entries were found there on 2026-12-11)."""
    base = tmp_path_factory.mktemp("scratch")
    before, tempfile.tempdir = tempfile.tempdir, str(base)
    try:
        yield
    finally:
        tempfile.tempdir = before
        shutil.rmtree(base, ignore_errors=True)
@pytest.fixture(autouse=True, scope="module")
def _stdlib_tls_between_files():
    """A process injects truststore once, at its entry, before any client library is imported. A test file that
    reaches `tls.install()` (a model call, a gateway) injects it mid-run instead; a library another file imported
    earlier would then build its stdlib `SSLContext` under truststore's name and recurse. Each file starts on the
    stdlib, as `main`'s test fixtures leave it (`pooled_state_reset`)."""
    yield
    if ssl.SSLContext.__module__ != "ssl":
        truststore.extract_from_ssl()
    tls.reset()


def _processes_homed_under(root: Path) -> list[psutil.Process]:
    """This user's processes whose `HERMES_HOME` lies under `root`: what a test started on its own home."""
    found = []
    for process in psutil.process_iter():
        if process.pid == os.getpid():
            continue
        try:
            if process.uids().real != os.getuid():
                continue
            home = process.environ().get("HERMES_HOME")
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        if home and Path(home).is_relative_to(root):
            found.append(process)
    return found


def _reap(root: Path) -> list[str]:
    """Wait briefly for processes homed under `root` to end (a test may have just signalled them), kill the
    rest and describe them. Each one is a process its test left running: a gateway daemon, a server."""
    _, alive = psutil.wait_procs(_processes_homed_under(root), timeout=5)
    left = []
    for process in alive:
        try:
            left.append(f"pid {process.pid}: {' '.join(process.cmdline())[:200]}")
            process.kill()
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
    return left


@pytest.fixture(autouse=True)
def _no_process_outlives_its_test(request: pytest.FixtureRequest):
    """A test that leaves a process running on its own home fails, and the process is killed. Daemons that
    outlived their tests (gateways started by `--ensure`, servers) once piled up to about 2,000 processes."""
    root = request.getfixturevalue("tmp_path") if "tmp_path" in request.fixturenames else None
    yield
    if root is None:
        return
    left = _reap(root)
    if left:
        pytest.fail("the test left processes running on its home:\n" + "\n".join(left), pytrace=False)


@pytest.fixture(scope="session", autouse=True)
def _no_process_outlives_the_run(tmp_path_factory: pytest.TempPathFactory):
    """The same check over the whole run's temporary directory, for processes started by module and session
    fixtures or on `tempfile` directories."""
    yield
    left = _reap(tmp_path_factory.getbasetemp())
    if left:
        pytest.fail("processes were left running on this run's homes:\n" + "\n".join(left), pytrace=False)
