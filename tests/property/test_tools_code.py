"""execute_code's bug classes, through the real handler and real interpreters.

- TS11: no 8-character piece of a vendor-format secret survives in the result or the spill file,
  wherever the 50 KB cap (20,000-byte head, 30,000-byte tail) cuts the script's output. The first
  `@example` is the class's baseline counterexample shape (`trunc2.py`): an 83-character
  `sk-ant-api03-` key starting one character before the tail cut, where a cut-then-redact order left
  82 of its 83 characters.
- TS13: after a timeout, an interrupt, a reset or the conversation's end, nothing the cell started
  is alive: setsid'd children and ones that ignore SIGTERM included. The `@example` is a
  SIGTERM-ignoring, setsid'd grandchild left behind by a timed-out cell.
"""

import json
import os
import tempfile
import threading
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model.cancel import Stop
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("linux")

SECRETS = {
    "anthropic": "sk-ant-api03-" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA" * 2 + "-AA",
    "github": "ghp_" + "R4tL8wN3jH6yB1cF5dG0sAZq7xK2mP9vXy12",
}
TOTAL = 60_000                              # bytes printed: over the 50,000 cap
TAIL_CUT = TOTAL - 30_000                   # the first byte the tail keeps
HEAD_CUT = 20_000                           # the first byte the head drops


def _ctx(tmp: Path, config: str = "") -> ToolContext:
    home = tmp / "home"
    home.mkdir()
    (tmp / "work").mkdir()
    (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp)}
    return ToolContext(home=Home.at(home), cwd=tmp / "work", environ=environ,
                       config=ConfigStore(home).load(lookup=environ.get), session_id="p", platform="cli",
                       state=ConversationState())


def _leaks(text: str, secret: str) -> bool:
    return any(secret[i:i + 8] in text for i in range(len(secret) - 7))


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(kind=st.sampled_from(sorted(SECRETS)), cut=st.sampled_from([TAIL_CUT, HEAD_CUT]), shift=st.integers(-90, 5))
@example(kind="anthropic", cut=TAIL_CUT, shift=-1)
def test_ts11_no_secret_fragment_survives_the_cut(kind: str, cut: int, shift: int) -> None:
    secret = SECRETS[kind]
    at = cut + shift
    script = (f"import sys\nsys.stdout.write('a' * {at} + ' ' + {secret!r} + ' ' + "
              f"'b' * ({TOTAL} - {at} - {len(secret) + 2}))")
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        try:
            result = json.loads(execute_code({"code": script}, ctx))
        finally:
            ctx.state.close()
        assert result["stdout_truncated"], result
        assert not _leaks(result["output"], secret)
        assert not _leaks(Path(result["stdout_spill_path"]).read_text(), secret)


ENDINGS = st.sampled_from(["timeout", "interrupt", "close", "reset"])


def _alive(marker: str) -> list[int]:
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker.encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                found.append(int(pid))
        except OSError:
            continue
    return found


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(ending=ENDINGS, setsid=st.booleans(), ignore_term=st.booleans(), depth=st.integers(1, 3))
@example(ending="timeout", setsid=True, ignore_term=True, depth=2)
def test_ts13_nothing_a_cell_started_survives_its_end(ending: str, setsid: bool, ignore_term: bool,
                                                     depth: int) -> None:
    marker = f"hermes-ts13-{os.getpid()}-{time.monotonic_ns()}"
    inner = f"{'trap \"\" TERM; ' if ignore_term else ''}sleep 60; : {marker}"
    for _ in range(depth - 1):
        inner = f"sh -c '{inner.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}' & wait"
    argv = (["setsid"] if setsid else []) + ["sh", "-c", inner]
    start = f"import subprocess\nsubprocess.Popen({argv!r})\n"
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp), "code_execution:\n  timeout: 2\n")
        try:
            if ending == "timeout":
                execute_code({"code": start + "import time\ntime.sleep(30)"}, ctx)
            elif ending == "interrupt":
                threading.Timer(1.0, lambda: ctx.cancel.set(Stop("stop"))).start()
                execute_code({"code": start + "import time\ntime.sleep(30)"}, ctx)
            else:
                execute_code({"code": start + "import time\ntime.sleep(0.5)"}, ctx)
                if ending == "reset":
                    execute_code({"code": "pass", "reset": True}, ctx)
        finally:
            ctx.state.close()
        deadline = time.monotonic() + 5
        while _alive(marker) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert _alive(marker) == []
