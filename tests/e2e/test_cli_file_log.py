"""Every `hermes` command logs to its home's files, as `main`'s `hermes_logging.setup_logging` does.

A plugin's CLI command (code the person installed, run inside the `hermes` process) logs an INFO and a WARNING
record carrying an API key. The terminal shows only what the command prints: before, nothing installed a handler
and the warning reached the terminal as a bare line through Python's last-resort handler. agent.log holds both
records, errors.log the warning, each in `main`'s line format with the key masked unless redaction is off.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "noisy"
name = "Noisy"
version = "1.0.0"
api = 1
description = "Logs while it works."

[[cli]]
name = "noisy"
help = "Log and print"
handler = "cli:run"
"""

CODE = """\
import logging

log = logging.getLogger("noisy.worker")


def run(args, ctx) -> int:
    log.debug("the work in detail")
    log.info("starting the work")
    log.warning("the upstream refused key %s", ctx.environ["NOISY_KEY"])
    print("done")
    return 0
"""

LINE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (DEBUG|INFO|WARNING) noisy\.worker: (.*)$")


def run(home: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    base.update(HERMES_HOME=str(home), NO_COLOR="1", **env)
    return subprocess.run([str(HERMES), *args], env=base, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=60, check=False, cwd=home.parent)


def _records(path: Path) -> list[tuple[str, str]]:
    return [(match[1], match[2]) for line in path.read_text().splitlines() if (match := LINE.match(line))]


@pytest.mark.parametrize("redact, level", [(True, None), (False, None), (True, "DEBUG"), (True, "warning")])
def test_a_command_logs_to_the_home_and_not_the_terminal(tmp_path: Path, redact: bool, level: str | None) -> None:
    """`logging.level` sets agent.log's threshold (DEBUG included; default INFO); errors.log keeps WARNING."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(f"security:\n  redact_secrets: {str(redact).lower()}\n"
                                      + (f"logging:\n  level: {level}\n" if level else ""))
    source = tmp_path / "noisy"
    source.mkdir()
    (source / "plugin.toml").write_text(MANIFEST)
    (source / "cli.py").write_text(CODE)
    for step in (("plugins", "install", str(source)), ("plugins", "enable", "noisy")):
        done = run(home, *step)
        assert done.returncode == 0, done.stdout + done.stderr
    key = "-".join(("sk", "proj", "Zq3" * 12))  # built here: a literal would read as a leaked key

    ran = run(home, "noisy", NOISY_KEY=key)

    assert (ran.returncode, ran.stdout, ran.stderr) == (0, "done\n", "")
    shown = key if not redact else None
    agent, errors = _records(home / "logs" / "agent.log"), _records(home / "logs" / "errors.log")
    wanted = {None: ["INFO", "WARNING"], "DEBUG": ["DEBUG", "INFO", "WARNING"], "warning": ["WARNING"]}[level]
    assert [name for name, _ in agent] == wanted and [name for name, _ in errors] == ["WARNING"]
    for text in (agent[-1][1], errors[0][1]):
        assert text.startswith("the upstream refused key sk-")
        assert (key in text) == (shown is not None)
