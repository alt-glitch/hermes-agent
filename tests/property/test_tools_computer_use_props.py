"""computer_use bug classes as properties.

- TS13: closing the driver session ends the driver's whole process tree, including children that left
  its session (`setsid`) and ones that ignore SIGTERM. Driven with real processes: a stand-in driver
  (a Python script speaking nothing) that forks such children.
- Hard blocks (the bug-class history: `ctrl-alt-delete` slipped past a `+`-only split): every spelling of
  a blocked combo (aliases, case, `+` or `-`, extra keys, any order) is refused before approval.
  Counterexample from `main`'s history: `ctrl-alt-del`.

Broken variants and their failures: `_refs/tmp/tools3/media/broken/computer_use-*.txt`.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.tools.desktop.computer_use import handler
from hermes.tools.desktop.computer_use.driver_client import McpClient

pytestmark = pytest.mark.platforms("linux")

DRIVER = r"""
import os, signal, sys, time
marker, setsid, ignore, kids = sys.argv[1], sys.argv[2] == "1", sys.argv[3] == "1", int(sys.argv[4])
for _ in range(kids):
    if os.fork() == 0:
        if setsid:
            os.setsid()
        if ignore:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        os.execvp(sys.executable, [sys.executable, "-c", "import time; time.sleep(300)", marker])
if ignore:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
time.sleep(300)
"""


def _alive(marker: str) -> list[int]:
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker.encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
                if state not in ("Z", "X"):
                    found.append(int(pid))
        except OSError:
            continue
    return found


@settings(max_examples=8, deadline=None)
@given(setsid=st.booleans(), ignore=st.booleans(), kids=st.integers(min_value=0, max_value=2))
@example(setsid=True, ignore=True, kids=2)
def test_ts13_closing_ends_the_driver_tree(tmp_path_factory: pytest.TempPathFactory, setsid: bool, ignore: bool,
                                           kids: int) -> None:
    marker = f"hermes-ts13-{os.getpid()}-{time.monotonic_ns()}"
    client = McpClient([sys.executable, "-c", DRIVER, marker, str(int(setsid)), str(int(ignore)), str(kids)],
                       {"PATH": os.environ["PATH"]}, str(tmp_path_factory.getbasetemp()))
    deadline = time.monotonic() + 5
    while len(_alive(marker)) < kids + 1 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(_alive(marker)) == kids + 1
    client.close()
    assert _alive(marker) == []


ALIASES = {"ctrl": ("ctrl", "control", "Ctrl", "CONTROL"), "option": ("alt", "option", "⌥", "Alt"),
           "cmd": ("cmd", "command", "⌘", "Cmd"), "win": ("win", "windows", "super", "meta"),
           "shift": ("shift", "Shift"), "delete": ("delete", "Delete"), "del": ("del", "DEL"), "q": ("q", "Q"),
           "l": ("l", "L"), "backspace": ("backspace", "Backspace"), "f4": ("f4", "F4")}


@st.composite
def spellings(draw: st.DrawFn) -> str:
    combo = draw(st.sampled_from(sorted(sorted(c) for c in handler.BLOCKED_KEYS)))
    keys = [draw(st.sampled_from(ALIASES[k])) for k in combo]
    keys += draw(st.lists(st.sampled_from(["a", "tab", "enter"]), max_size=1))
    keys = draw(st.permutations(keys))
    separators = [draw(st.sampled_from(["+", "-", " + ", " - "])) for _ in keys[1:]]
    return keys[0] + "".join(s + k for s, k in zip(separators, keys[1:], strict=True))


@settings(max_examples=300, deadline=None)
@given(spellings())
@example("ctrl-alt-del")
def test_every_spelling_of_a_blocked_combo_is_refused(keys: str) -> None:
    refused = handler.hard_block("key", {"keys": keys})
    assert refused is not None and "blocked key combo" in refused
