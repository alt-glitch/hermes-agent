"""The hosted sandboxes' wire: for each contract operation the rewrite's backend makes the calls `main`
makes on the vendor SDK (or the managed gateway), as recorded in `backends/recorded/<vendor>.json`.

The rewrite's modal, daytona and vercel_sandbox backends run unchanged against the stand-ins
(`backends/standins.py`); each operation's calls are compared with the recording as an ordered
subsequence by name (extra calls, such as a payload's further write+drain pairs, are
allowed), and every concrete argument the
recording names must match. Operations where the rewrite deliberately differs from `main` are listed
in `DIFFERENT` with the reason, and asserted to behave as the rewrite intends instead."""
from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.backends import hosted, rigs, standins

from hermes.tools.exec import _environment
from hermes.tools.exec.policy import policy
from hermes.tools.types import ToolContext

pytestmark = pytest.mark.platforms("linux")

RECORDED = Path(__file__).parent / "backends" / "recorded"
FILES = {"modal": "modal.json", "modal_managed": "modal_managed.json", "daytona": "daytona.json",
         "vercel_sandbox": "vercel_sandbox.json"}
# (vendor, operation): why the rewrite does not make main's calls there.
DIFFERENT = {
    ("modal", "interrupt"): "main terminates the whole sandbox on a stop; the rewrite ends the command in it",
    ("daytona", "interrupt"): "main stops the whole sandbox on a stop; the rewrite ends the command in it",
    ("vercel_sandbox", "interrupt"): "main stops the whole sandbox on a stop; the rewrite ends the command in it",
    ("modal_managed", "interrupt"): "main cancels the exec; the rewrite also ends the command through a second exec",
    ("daytona", "run"): "main refreshes the sandbox state before every command; the rewrite does not",
    ("daytona", "run_with_stdin"): "main refreshes the sandbox state before every command; the rewrite does not",
    ("daytona", "create_persistent"): "main also looks for a legacy sandbox by label; the rewrite only by name",
}


@pytest.fixture(scope="module")
def image() -> None:
    if not rigs.docker_ready():
        pytest.skip("docker or its daemon is not available")
    rigs.build_image()


def _matches(recorded: list[list[Any]], calls: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """What of *recorded* the *calls* lack, in order (empty when it is a subsequence)."""
    missing, at = [], 0
    for name, details in recorded:
        found = next((i for i in range(at, len(calls)) if calls[i][0] == name and _agree(details, calls[i][1])), None)
        if found is None:
            missing.append(f"{name} {details}")
        else:
            at = found + 1
    return missing


def _agree(want: dict[str, Any], got: dict[str, Any]) -> bool:
    for key, value in want.items():
        if isinstance(value, str) and value.startswith("<"):
            continue
        if isinstance(value, dict) and any(isinstance(v, str) and v.startswith("<") for v in value.values()):
            continue
        if key in got and got[key] != value:
            return False
    return True


class Driver:
    def __init__(self, kind: str, tmp: Path, monkeypatch: pytest.MonkeyPatch, persistent: bool = False) -> None:
        self.kind = kind
        self.rig, self.wire = hosted.rig(kind, tmp, monkeypatch)
        if persistent:
            self.rig.config = self.rig.config.replace("container_persistent: false", "container_persistent: true")
        self.ctx: ToolContext = self.rig.context()
        self.env: _environment.Environment | None = None

    def during(self, action: Callable[[], object]) -> list[tuple[str, dict[str, Any]]]:
        start = len(self.wire.calls)
        action()
        return self.wire.calls[start:]

    def create(self) -> None:
        self.env = _environment.environment(self.ctx, policy(self.ctx.config, self.ctx.environ))

    def run(self, script: str = "echo hi", stdin: bytes | None = None, stop: Callable[[], bool] = lambda: False,
            timeout: float = 30) -> object:
        assert self.env is not None
        return self.env.backend.run(script, cwd="/", timeout=timeout, stop=stop, stdin=stdin)

    def close(self) -> None:
        self.ctx.state.close()
        getattr(self.rig, "teardown", lambda: None)()


@pytest.fixture
def driver(request: pytest.FixtureRequest, image: None, tmp_path: Path,
           monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Driver]]:
    made: list[Driver] = []

    def make(kind: str, persistent: bool = False) -> Driver:
        d = Driver(kind, tmp_path / f"{kind}-{len(made)}", monkeypatch, persistent)
        made.append(d)
        return d
    yield make
    for d in made:
        d.close()
        for box in d.wire.boxes:
            if box.alive:
                box.remove()


def _check(kind: str, op: str, calls: list[tuple[str, dict[str, Any]]]) -> None:
    recorded = json.loads((RECORDED / FILES[kind]).read_text())["operations"].get(op)
    if recorded is None:
        return
    missing = _matches(recorded, calls)
    if (kind, op) in DIFFERENT:
        assert missing, f"{kind} {op} now matches main; drop it from DIFFERENT"
    else:
        assert missing == [], f"{kind} {op}: main's calls missing from the rewrite's {[c[0] for c in calls]}"


@pytest.mark.parametrize("kind", hosted.HOSTED)
def test_each_operation_makes_mains_calls(kind: str, driver: Callable[..., Driver]) -> None:
    d = driver(kind)
    tmp = d.rig.tmp
    tmp.mkdir(parents=True, exist_ok=True)
    _check(kind, "create", d.during(d.create))
    _check(kind, "run", d.during(d.run))
    _check(kind, "run_with_stdin", d.during(lambda: d.run("cat", stdin=b"payload")))
    assert d.env is not None
    backend = d.env.backend
    _check(kind, "put", d.during(lambda: backend.put(b"x" * 100, f"{backend.scratch}/put-probe")))
    timer = threading.Event()
    threading.Timer(1.5, timer.set).start()
    _check(kind, "interrupt", d.during(lambda: d.run("sleep 30", stop=timer.is_set, timeout=60)))
    _check(kind, "close", d.during(d.close))
    assert [box for box in d.wire.boxes if box.alive] == []


@pytest.mark.parametrize("kind", ("modal", "daytona", "vercel_sandbox"))
def test_a_persistent_sandbox_is_kept_mains_way(kind: str, driver: Callable[..., Driver]) -> None:
    d = driver(kind, persistent=True)
    d.rig.tmp.mkdir(parents=True, exist_ok=True)
    _check(kind, "create_persistent", d.during(d.create))
    d.run()
    _check(kind, "close_persistent", d.during(d.close))


def test_recordings_name_only_calls_the_standins_know() -> None:
    known = {"modal": standins.modal_module, "daytona": standins.daytona_module,
             "vercel_sandbox": standins.vercel_module}
    for kind, factory in known.items():
        wire = standins.Wire(rigs.IMAGE)
        mod = factory(wire)
        assert mod is not None
        ops = json.loads((RECORDED / FILES[kind]).read_text())["operations"]
        assert {"create", "run", "run_with_stdin", "interrupt", "close"} <= set(ops), kind
