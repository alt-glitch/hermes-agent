"""`hermes logs` as a process over a real log file: each filter keeps a record's continuation lines
with it, and every refusal is `main`'s message (outputs captured from `main` on the same file)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

NEW = Path(sys.executable).parent / "hermes"
LOG = ("2026-12-10 10:00:00,001 INFO gateway.run: started\n"
       "2026-12-10 10:00:01,002 WARNING tools.terminal_tool: slow\nTraceback line\n  frame\n"
       "2026-12-10 10:00:02,003 ERROR [sess_abc] agent.loop: boom\n2026-12-10 10:00:03,004 DEBUG cli.repl: dbg\n")


def run(home: Path, *argv: str) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), HOME=str(home.parent), NO_COLOR="1")
    done = subprocess.run([str(NEW), *argv], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=60)
    return done.returncode, done.stdout


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "h" / "logs").mkdir(parents=True)
    (tmp_path / "h" / "logs" / "agent.log").write_text(LOG)
    return tmp_path / "h"


@pytest.mark.parametrize("argv, header, body", [
    ((), "(last 50)", LOG),
    (("-n", "2"), "(last 2)", LOG.splitlines(keepends=True)[-2:]),
    (("--level", "warning"), "[level>=WARNING] (last 50)", LOG.splitlines(keepends=True)[1:5]),
    (("--session", "sess_abc"), "[session=sess_abc] (last 50)", LOG.splitlines(keepends=True)[4:5]),
    (("--component", "tools"), "[component=tools] (last 50)", LOG.splitlines(keepends=True)[1:4]),
])
def test_filters_keep_whole_records(home: Path, argv: tuple[str, ...], header: str, body: str | list[str]) -> None:
    code, out = run(home, "logs", *argv)
    assert code == 0
    assert out == f"--- ~/h/logs/agent.log {header} ---\n" + "".join(body)


@pytest.mark.parametrize("argv, message", [
    (("--component", "nope"), "Unknown component: 'nope'. Available: agent, cli, cron, gateway, gui, tools\n"),
    (("--since", "5x"), "Invalid --since value: '5x'. Use format like '1h', '30m', '2d'.\n"),
    (("--level", "LOUD"), "Invalid --level: 'LOUD'. Use DEBUG, INFO, WARNING, ERROR, or CRITICAL.\n"),
    (("bogus",), "Unknown log: 'bogus'. Available: agent, desktop, errors, gateway, gui, handoff, mcp, update\n"),
])
def test_refusals(home: Path, argv: tuple[str, ...], message: str) -> None:
    assert run(home, "logs", *argv) == (1, message)


def test_list_and_missing(home: Path) -> None:
    code, out = run(home, "logs", "list")
    assert code == 0 and out.startswith("Log files in ~/h/logs/:\n\n  agent.log                     233B   just now\n")
    code, out = run(home, "logs", "gateway")
    assert (code, out) == (1, f"Log file not found: {home}/logs/gateway.log\n"
                              "(Logs are created when Hermes runs — try 'hermes chat' first)\n")


def test_explicit_cli_log_supports_a_stable_link_but_not_a_directory(home: Path) -> None:
    log = home / "logs" / "gui.log"
    log.symlink_to(home / "logs" / "agent.log")
    assert run(home, "logs", "gui", "-n", "1") == (
        0, "--- ~/h/logs/gui.log (last 1) ---\n" + LOG.splitlines(keepends=True)[-1]
    )
    log.unlink()
    log.mkdir()
    code, message = run(home, "logs", "gui")
    assert code == 1 and "Cannot read log" in message
