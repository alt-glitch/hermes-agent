"""Only a local, confirmed mutation needs a quiet database."""

import os
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.store import holders
from hermes.store.sessions import open_state


def test_invalid_days_and_empty_previews_still_work_when_other_clients_have_the_database(tmp_path: Path) -> None:
    from tests.integration.test_gateway_profiles import hermes

    with closing(open_state(tmp_path)):
        invalid = hermes(tmp_path, "sessions", "prune", "--never-active", "--older-than", "invalid")
        assert invalid.returncode == 1
        assert "--older-than 'invalid' is not a duration" in invalid.stdout
        empty = hermes(tmp_path, "sessions", "prune", "--never-active", "--yes")
        assert empty.returncode == 0
        assert "No never-active keyed sessions" in empty.stdout


@pytest.mark.parametrize(("name", "argv", "possible"), [
    ("hermes", ["hermes", "gateway", "run"], True),
    ("hermes-clipboard", ["hermes-clipboard"], False),
    ("python3", ["python3", "-W", "error", "-m", "hermes.cli"], True),
    ("python", ["python", "-mhermes.rpc"], True),
    ("python", ["python", "-m", "gateway.run"], True),
    ("python", ["python", "lib/gateway/run.py"], True),
    ("python", ["python", "desktop-gateway.py"], True),
    ("python", ["python", "-I", "-c", "from hermes.cli.main import main; main()"], True),
    ("python", ["python", "-m", "other", "-m", "gateway.run"], False),
    ("python", ["python", "-IW", "ignore", "-Bmhermes.rpc"], True),
    ("python", ["python", "-Xdev", "--", "hermes_cli/main.py"], True),
    ("python", ["python", "-I", "-c", "from hermes_cli.main import main; main()"], True),
    ("python", ["python", "-m", "pytest", "-c", "import hermes_bootstrap"], False),
    ("python", ["python", "--", "-m", "hermes.cli"], False),
    ("python", ["python", "cli.py"], True),
    ("python", ["python", "run_agent.py"], True),
    ("python", ["python", "/work/bin/hermes.exe"], True),
    ("python", ["python", "-mhermesx"], False),
    ("python", ["python", "-cprint('ok')", "run_agent.py"], False),
    ("python", ["python", "-I", "-m", "hermes.services.maintenance", "tick"], True),
    ("python", ["python", "-m", "pytest", "hermes.cli"], False),
    ("python3", ["python3", "-c", "print('hermes')"], False),
    ("python", ["python", "-m", "hermes.cli_gateway"], True),
    ("python3", ["python3", "-I", "/work/bin/hermes", "gateway", "run"], True),
])
def test_unreadable_process_is_identified_by_launch_target(
        name: str, argv: list[str], possible: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    import psutil

    process = psutil.Process()
    monkeypatch.setattr(process, "name", lambda: name)
    monkeypatch.setattr(process, "cmdline", lambda: argv)
    assert holders._possible_owner(process) is possible


@pytest.mark.skipif(sys.platform != "linux", reason="Linux procfs may reject reads during exec")
@pytest.mark.parametrize(("after_exec", "expected"), [
    ("quiet", None), ("gone", None), ("reader", "another process is using"),
    ("private", "holder scan incomplete"),
])
def test_a_launch_between_enumeration_and_descriptor_read_is_checked_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_exec: str, expected: str | None) -> None:
    import psutil

    pid = os.getpid() + 1
    launch = SimpleNamespace(pid=pid, name=lambda: "hermes", uids=lambda: SimpleNamespace(effective=os.geteuid()))
    attempts = 0

    def descriptors(process: int, watched: set[str], identities: set[tuple[int, int]]) -> bool:
        nonlocal attempts
        assert process == pid
        attempts += 1
        if attempts == 1 or after_exec == "private":
            raise PermissionError("exec in progress")
        if after_exec == "gone":
            raise ProcessLookupError
        return after_exec == "reader"

    monkeypatch.setattr(psutil, "process_iter", lambda: iter([launch]))
    monkeypatch.setattr(holders, "_linux_holds", descriptors)
    refusal = holders.refusal(tmp_path / "state.db", "optimize")
    if expected is None:
        assert refusal is None
    else:
        assert refusal is not None and expected in refusal
    assert 2 <= attempts <= 4


@pytest.mark.skipif(sys.platform != "linux", reason="Linux procfs may reject reads during exec")
@pytest.mark.parametrize(("outcome", "expected"), [
    ("quiet", None), ("exited", None), ("reader", "another process is using"),
    ("later-reader", "another process is using"), ("denied", "holder scan incomplete"),
])
def test_delayed_exec_gets_one_shared_wait_and_a_fresh_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str, expected: str | None,
) -> None:
    import psutil

    def launch(pid: int) -> SimpleNamespace:
        return SimpleNamespace(pid=pid, name=lambda: "hermes", uids=lambda: SimpleNamespace(effective=os.geteuid()))

    first = os.getpid() + 1
    second, arriving = first + 1, first + 2
    sleeps: list[float] = []
    checks: list[int] = []

    def launches():
        if sum(sleeps) < 0.1:
            return iter([launch(first), launch(second)])
        # Even if the next iteration misses one process, verify its descriptors directly.
        return iter([launch(first), launch(arriving)])

    def descriptors(pid: int, watched: set[str], identities: set[tuple[int, int]]) -> bool:
        checks.append(pid)
        if sum(sleeps) < 0.1:
            raise PermissionError("still changing executables")
        if pid == second:
            if outcome == "exited":
                raise ProcessLookupError
            if outcome == "denied":
                raise PermissionError("still private")
            return outcome == "reader"
        return pid == arriving and outcome == "later-reader"

    monkeypatch.setattr(holders, "time", SimpleNamespace(sleep=sleeps.append))
    monkeypatch.setattr(psutil, "process_iter", launches)
    monkeypatch.setattr(holders, "_linux_holds", descriptors)
    refusal = holders.refusal(tmp_path / "state.db", "prune")
    if expected is None:
        assert refusal is None
    else:
        assert refusal is not None and expected in refusal
    assert checks.count(second) == 4 and 0.1 <= sum(sleeps) <= 0.3


@pytest.mark.skipif(sys.platform != "linux", reason="Linux procfs may reject reads during exec")
@pytest.mark.parametrize("reading", [False, True])
def test_a_new_exec_during_the_followup_scan_is_also_rechecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reading: bool,
) -> None:
    import psutil

    sleeps: list[float] = []
    processes: list[SimpleNamespace] = []
    denials: dict[int, int] = {}

    def launches():
        if len(processes) < 2:
            pid = os.getpid() + len(processes) + 1
            processes.append(SimpleNamespace(pid=pid, name=lambda: "hermes",
                                             uids=lambda: SimpleNamespace(effective=os.geteuid())))
        return iter(processes)

    def descriptors(pid: int, watched: set[str], identities: set[tuple[int, int]]) -> bool:
        denials[pid] = denials.get(pid, 0) + 1
        if denials[pid] <= 3:
            raise PermissionError("starting")
        return reading and pid == os.getpid() + 2

    monkeypatch.setattr(holders, "time", SimpleNamespace(sleep=sleeps.append))
    monkeypatch.setattr(psutil, "process_iter", launches)
    monkeypatch.setattr(holders, "_linux_holds", descriptors)
    refusal = holders.refusal(tmp_path / "state.db", "prune")
    if reading:
        assert refusal and "another process is using" in refusal
    else:
        assert refusal is None
    assert len(processes) == 2 and sum(sleeps) < 0.5


@pytest.mark.skipif(sys.platform != "linux", reason="Linux procfs may reject reads during exec")
@pytest.mark.parametrize("launches", [3, 20])
def test_repeated_arrivals_wait_for_settlement_but_never_forever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launches: int,
) -> None:
    import psutil

    sleeps: list[float] = []
    attempts: dict[int, int] = {}

    def arrivals():
        pid = os.getpid() + len(attempts) + 1
        if len(attempts) >= launches:
            return iter([])
        return iter([SimpleNamespace(pid=pid, name=lambda: "hermes", uids=lambda: SimpleNamespace(
            effective=os.geteuid()))])

    def descriptors(pid: int, watched: set[str], identities: set[tuple[int, int]]) -> bool:
        attempts[pid] = attempts.get(pid, 0) + 1
        if attempts[pid] <= 3:
            raise PermissionError("starting")
        raise ProcessLookupError

    monkeypatch.setattr(holders, "time", SimpleNamespace(sleep=sleeps.append))
    monkeypatch.setattr(psutil, "process_iter", arrivals)
    monkeypatch.setattr(holders, "_linux_holds", descriptors)
    refusal = holders.refusal(tmp_path / "state.db", "prune")
    if launches == 3:
        assert refusal is None and list(attempts.values()) == [4, 4, 4]
    else:
        assert refusal and "holder scan incomplete" in refusal
    assert sum(sleeps) <= 1
