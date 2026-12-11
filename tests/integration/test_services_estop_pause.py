"""`hermes pause` / `hermes resume` through the real `hermes`, and the reader dispatchers call, on real files:
a profile sees its own sentinel and the root's; resume lifts both; any file there pauses (fail safe).
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

from hermes.core.estop import Estop, Gate, paused_reply
from hermes.core.home import Home

HERMES = Path(sys.executable).parent / "hermes"
HELD = (
    "    Cron dispatch, kanban dispatch, and new gateway turns (messaging and interactive\n"
    "    CLI, TUI and Desktop turns alike) are on hold. In-flight work keeps running.\n"
    "    Run `hermes resume` to lift the pause.\n"
)


def hermes(root: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(root.parent / "u"), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
    return subprocess.run([str(HERMES), *argv], env=env, capture_output=True, text=True, timeout=60, check=False)


def test_pause_then_resume_as_main_prints_them(tmp_path: Path) -> None:
    root = tmp_path / "h"
    root.mkdir()
    assert hermes(root, "resume").stdout == f"Hermes is not paused (no sentinel at {root}/ESTOP).\n"
    assert hermes(root, "pause").stdout == f"⏸️  Hermes paused\n    sentinel: {root}/ESTOP\n{HELD}"
    again = hermes(root, "pause", "--reason", "deploy")
    assert again.stdout == f"⏸️  Still paused — reason: deploy\n    sentinel: {root}/ESTOP\n{HELD}"
    body = json.loads((root / "ESTOP").read_text())
    assert list(body) == ["engaged_at", "reason"] and body["reason"] == "deploy"
    assert hermes(root, "resume").stdout == "▶️  Hermes resumed — dispatch picks up on the next tick.\n"
    assert not (root / "ESTOP").exists()


def test_a_profile_honours_the_root_pause_and_lifts_it(tmp_path: Path) -> None:
    root = tmp_path / "h"
    (root / "profiles" / "w").mkdir(parents=True)
    (root / "profiles" / "w" / "config.yaml").write_text("")
    hermes(root, "pause", "--reason", "root")
    profile = Estop.of(Home.at(root / "profiles" / "w"))
    state = profile.state()
    assert state is not None and state.reason == "root"
    assert paused_reply(profile) == (
        "⏸️ Hermes is paused (root). New work is on hold; run `hermes resume` to pick things back up."
    )
    assert hermes(root, "-p", "w", "pause").stdout.startswith("⏸️  Still paused\n")
    assert hermes(root, "-p", "w", "resume").returncode == 0
    assert not (root / "ESTOP").exists() and not (root / "profiles" / "w" / "ESTOP").exists()
    hermes(root, "-p", "w", "pause")
    assert not Estop.of(Home.at(root)).paused()  # a profile's own pause holds that profile only


def test_any_file_at_the_sentinel_pauses_and_the_gate_logs_once(tmp_path: Path, caplog) -> None:
    home = Home.at(tmp_path)
    estop = Estop.of(home)
    gate = Gate(estop, "cron", logging.getLogger("t.estop"))
    caplog.set_level(logging.INFO, "t.estop")
    assert not gate.held()
    (tmp_path / "ESTOP").write_bytes(b"\xff not json")
    assert gate.held() and gate.held()
    assert paused_reply(estop) == "⏸️ Hermes is paused. New work is on hold; run `hermes resume` to pick things back up."
    assert len(caplog.records) == 1
    estop.lift()
    assert not gate.held()
    estop.engage("again")
    assert gate.held()
    assert len(caplog.records) == 2 and "(reason: again)" in caplog.records[1].getMessage()
