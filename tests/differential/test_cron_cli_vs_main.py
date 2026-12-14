"""`hermes cron` against `main`'s transcripts: each command of a transcript captured from `main` on a
prepared home (`_refs/tmp/cron/main-outputs/*.txt`, homes under `_refs/tmp/cron/main-homes/`) is run in
order on a copy of that home, and its exit code and output must equal `main`'s, with instants, ids
and wall times masked (the transcripts were captured on 2026-12-11 and the clock has moved).

Skipped unless `HERMES_MAIN` names `main`'s checkout (the transcripts live beside it in `_refs`).
Commands this build does not have yet are listed in `NOT_BUILT` and must say so (exit 69); `LIVE_ONLY` ones
read the wall clock and are compared live elsewhere.
"""

import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REFS = Path("/home/dev/workspaces/_refs/tmp/cron")
HERMES = str(Path(sys.executable).parent / "hermes")
NOT_BUILT: tuple[str, ...] = ()
# `doctor` reports how overdue each job is against the wall clock: a transcript captured hours ago cannot be
# replayed. It is compared live, both builds on one home at one moment, in `test_cron_failures_vs_main.py`.
LIVE_ONLY = ("hermes cron doctor",)
_MASK = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?[+-]\d{2}:\d{2}|\d{4}-\d{2}-\d{2} \d{2}:\d{2}"
                   r"|\b[0-9a-f]{32}\b|\b[0-9a-f]{12}\b")
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_MAIN") or not REFS.is_dir(),
                                 reason=f"needs HERMES_MAIN and main's homes and transcripts captured at {REFS}")]


def _blocks(text: str) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("$ "):
            out.append((line[2:], []))
        elif out and not line.startswith("# "):
            out[-1][1].append(line)
    return out


def _mask(lines: list[str]) -> str:
    text = "\n".join(lines).rstrip("\n")
    text = re.sub(r"Overdue: +(\S+)  \(.*\)", r"Next run:  \1", text)
    text = re.sub(r"⚠ Next run (\S+) is OVERDUE — .*", r"Next run: \1", text)
    return _MASK.sub("<X>", text)


@pytest.mark.parametrize(("transcript", "home"), [("empty.txt", "cli-empty"), ("populated.txt", "cli-populated")])
def test_transcript(transcript: str, home: str, tmp_path: Path) -> None:
    copy = tmp_path / "home"
    shutil.copytree(REFS / "main-homes" / home, copy, symlinks=True)
    env = {"HERMES_HOME": str(copy), "TZ": "UTC", "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": str(tmp_path)}
    differ: list[str] = []
    for command, expected in _blocks((REFS / "main-outputs" / transcript).read_text()):
        argv = shlex.split(command)
        run = subprocess.run([HERMES, *argv[1:]], capture_output=True, text=True, env=env, cwd=tmp_path)
        got = [f"[exit {run.returncode}]", *run.stdout.splitlines(),
               *(["[stderr]", *run.stderr.splitlines()] if run.stderr else [])]
        if command.startswith(NOT_BUILT):
            assert run.returncode == 69, command
            continue
        if command.startswith(LIVE_ONLY):
            continue
        if _mask(got) != _mask(expected):
            differ.append("\n".join(difflib.unified_diff(_mask(expected).splitlines(), _mask(got).splitlines(),
                                                         f"main: {command}", "rewrite", lineterm="", n=1)))
    assert not differ, "\n\n".join(differ)
