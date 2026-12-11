"""Is this home's gateway running (`hermes.core.liveness.gateway`), against real processes.

GATEWAY-LIVENESS (the audit's five answers: gateway, services, cli, cron, kanban): a gateway is proven
by a kernel lock its live process holds, never by a pid file; the look writes nothing and takes no
lock a starting gateway could trip on.
"""

import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core import proc
from hermes.core.liveness import Running, gateway

OURS = """
import sys, time
from hermes.core import proc
lease = proc.acquire(sys.argv[1] + "/gateway.lock", timeout=5)
assert lease
print("held", flush=True)
time.sleep(600)
"""
MAINS = """
import fcntl, json, os, sys, time
root = sys.argv[1]
fd = os.open(root + "/gateway.lock", os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
with open(root + "/gateway.pid", "w") as f:
    json.dump({"pid": os.getpid(), "kind": "hermes-gateway"}, f)
print("held", flush=True)
time.sleep(600)
"""


def _holder(script: str, root: Path) -> subprocess.Popen[str]:
    child = subprocess.Popen([sys.executable, "-c", script, str(root)], stdout=subprocess.PIPE, text=True)
    assert child.stdout is not None and child.stdout.readline() == "held\n"
    return child


def _stop(child: subprocess.Popen[str]) -> None:
    child.send_signal(signal.SIGKILL)
    child.wait(10)
    if child.stdout is not None:
        child.stdout.close()


def _files(root: Path) -> dict[str, int]:
    return {p.name: p.stat().st_mtime_ns for p in root.iterdir()}


@pytest.mark.platforms("linux", "macos")
def test_this_build_s_gateway_is_running_while_its_process_holds_the_lease(tmp_path: Path) -> None:
    assert gateway(tmp_path) is None and list(tmp_path.iterdir()) == []  # nothing there, nothing made
    child = _holder(OURS, tmp_path)
    try:
        before = _files(tmp_path)
        found = gateway(tmp_path)
        assert found == Running(child.pid, None, by_main=False)
        assert found is not None and found.owner is not None and found.owner.pid == child.pid
        assert _files(tmp_path) == before  # a look writes nothing
        assert not proc.acquire(tmp_path / "gateway.lock", timeout=5)  # and leaves the lease with its holder
    finally:
        _stop(child)
    assert gateway(tmp_path) is None  # the record is still there; its holder is not


@pytest.mark.platforms("linux", "macos")
def test_a_gateway_main_started_is_found_by_its_lock_and_pid_file(tmp_path: Path) -> None:
    child = _holder(MAINS, tmp_path)
    try:
        assert gateway(tmp_path) == Running(child.pid, None, by_main=True)
    finally:
        _stop(child)
    assert gateway(tmp_path) is None  # gateway.pid stays behind: a pid file alone proves nothing


def test_a_pid_file_or_a_stale_record_alone_is_no_gateway(tmp_path: Path) -> None:
    (tmp_path / "gateway.pid").write_text(str(os.getpid()), encoding="utf-8")  # a live pid, no lock
    state = f'{{"gateway_state": "running", "pid": {os.getpid()}}}'
    (tmp_path / "gateway_state.json").write_text(state, encoding="utf-8")
    assert gateway(tmp_path) is None
    lease = proc.acquire(tmp_path / "gateway.lock", timeout=5)
    assert lease
    try:
        assert gateway(tmp_path) == Running(os.getpid(), None, by_main=False)  # this process holds it
    finally:
        lease.release()
    assert gateway(tmp_path) is None


@pytest.mark.platforms("linux", "macos")
def test_main_s_lock_alone_proves_a_gateway_whose_pid_is_unnamed(tmp_path: Path) -> None:
    script = MAINS.replace('with open(root + "/gateway.pid", "w") as f:\n    json.dump({"pid": os.getpid(), '
                           '"kind": "hermes-gateway"}, f)\n', "")
    child = _holder(script, tmp_path)
    try:
        assert gateway(tmp_path) == Running(None, None, by_main=True)
    finally:
        _stop(child)
    assert gateway(tmp_path) is None
