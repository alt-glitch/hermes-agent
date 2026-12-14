"""A background process in a sandbox (docker, ssh, modal, ...) is watched through files it writes (`FileJob`). Its
end is told apart three ways (harness invariant 57): an exit status read from its exit file; still running; or gone
with no exit file: killed with its environment (a stopped or restarted container, an OOM kill), its status unknown
(`EXIT_UNSEEN`, which the process registry settles as `Lost(exit_unseen)`), never "running" forever and never exit 1.
main asks `kill -0` as well (process_registry_env_log.py); the rewrite read only the exit file.

Real processes, run through the local backend's `run` (the one call `FileJob` makes of any backend)."""

import contextlib
import os
import shutil
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.waiting import until

from hermes.tools.exec.backends.contract import EXIT_UNSEEN, FileJob
from hermes.tools.exec.backends.local import Local

pytestmark = pytest.mark.platforms("linux")


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[list[FileJob]]:
    started: list[FileJob] = []
    yield started
    for job in started:
        if job.pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(job.pid, signal.SIGKILL)


def _start(tmp_path: Path, jobs: list[FileJob], script: str) -> FileJob:
    backend = Local(bash=shutil.which("bash") or "/bin/bash", env={"PATH": os.environ["PATH"]}, skill_env={},
                    scratch=str(tmp_path / "scratch"), home=str(tmp_path))
    job = FileJob(backend, script, "/")
    jobs.append(job)
    return job


def _drain(job: FileJob) -> bytes:
    """Everything left to read once the job has ended."""
    printed = b""
    while (chunk := job.read()) is not None:
        printed += chunk
    return printed


def test_an_exit_status_is_read_from_its_file(tmp_path: Path, jobs: list[FileJob]) -> None:
    job = _start(tmp_path, jobs, "echo done; exit 3")
    until(lambda: job.read() is not None and job.poll() is not None, why="the job never ended")
    assert job.poll() == 3


def test_a_running_process_is_running(tmp_path: Path, jobs: list[FileJob]) -> None:
    job = _start(tmp_path, jobs, "echo up; sleep 600")
    printed = until(lambda: job.read(), why="it never printed")
    assert printed == b"up\n" and job.poll() is None
    assert job.read() == b"" and job.poll() is None


def test_a_process_killed_with_its_environment_ends_with_its_status_unknown(tmp_path: Path,
                                                                            jobs: list[FileJob]) -> None:
    job = _start(tmp_path, jobs, "echo up; sleep 600")
    until(lambda: job.read(), why="it never printed")
    assert job.pid is not None
    os.killpg(job.pid, signal.SIGKILL)   # what a stopped container or an OOM kill does: no exit file is written
    until(lambda: job.read() is not None and job.poll() is not None, why="still 'running' after it was killed")
    assert job.poll() is EXIT_UNSEEN
    assert _drain(job) == b""
