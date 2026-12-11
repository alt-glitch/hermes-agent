"""`hermes profile` forms this build does not have yet say so (exit 69) and leave every file as it was.

The real `hermes` process on a real home: each case adds the one thing that makes the form
unfinished here (a session store whose identity rows a delete or rename must settle, a gateway
service, a clone, an `--auto` description, a launch model on a named endpoint).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HERMES = Path(sys.executable).parent / "hermes"


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): (p.read_bytes() if p.is_file() else b"") for p in sorted(folder.rglob("*"))}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


CASES = {
    "delete with a session store": ("h/state.db", "", ["profile", "delete", "work", "-y"]),
    "rename with a session store": ("h/profiles/work/state.db", "", ["profile", "rename", "work", "job"]),
    "rename with a gateway service": ("u/.config/systemd/user/hermes-gateway-work.service", "[Unit]\n",
                                      ["profile", "rename", "work", "job"]),
    "create as a clone of logins": ("h/auth.json", "{}", ["profile", "create", "job", "--clone-all"]),
    "describe --auto": ("h/SOUL.md", "soul\n", ["profile", "describe", "work", "--auto"]),
    "create on a named endpoint": ("h/config.yaml", "model: {default: m, provider: lab}\nproviders: {lab: {}}\n",
                                   ["profile", "create", "job"]),
}


@pytest.mark.parametrize("name", CASES)
def test_unfinished_form_says_so_and_writes_nothing(name: str, tmp_path: Path) -> None:
    relative, text, argv = CASES[name]
    write(tmp_path / "h" / "config.yaml", "model: m\n")
    write(tmp_path / "h" / "profiles" / "work" / "config.yaml", "model: w\n")
    write(tmp_path / relative, text)
    before = files(tmp_path)
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([str(HERMES), *argv], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert (done.returncode, done.stdout) == (69, "")
    assert "not in this build" in done.stderr
    assert files(tmp_path) == before
