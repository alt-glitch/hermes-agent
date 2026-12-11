"""`hermes auth status <provider>` for every provider the picker lists, on a fresh home and on one where
every API-key provider's first key variable is set: the line each prints equals `main`'s, offline."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import hermes, launcher, requires_main

from hermes.model import inventory, providers

pytestmark = requires_main


def keys() -> str:
    names = list(dict.fromkeys(row.keys[0] for row in providers() if row.keys))
    return "".join(f"{name}=test-key-{i:04d}abcd\n" for i, name in enumerate(names, start=1))


def said(side: str, home: Path, provider: str) -> str:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parent), "LANG": "C.UTF-8", "TERM": "dumb",
           "NO_COLOR": "1", "BENCH_HOME": str(home), "HERMES_HOME": str(home), "HERMES_NO_UPDATE_CHECK": "1"}
    command = [str(launcher()), str(hermes())] if side == "main" else [str(Path(sys.executable).parent / "hermes")]
    done = subprocess.run(["unshare", "-rn", *command, "auth", "status", provider], env=env, capture_output=True,
                          text=True, timeout=120)
    lines = (done.stdout + done.stderr).strip().splitlines()
    return f"{done.returncode}: {lines[-1] if lines else ''}"


@pytest.mark.parametrize("with_keys", [False, True], ids=["fresh", "keys"])
def test_auth_status_says_what_main_says(with_keys: bool, tmp_path: Path) -> None:
    ids = [view.id for view in inventory(tmp_path, {}, {}).picker]
    differ = []
    for side in ("main", "rewrite"):
        (tmp_path / side / "home").mkdir(parents=True)
        (tmp_path / side / "home" / ".env").write_text(keys() if with_keys else "")
    for provider in ids:
        main, ours = (said(side, tmp_path / side / "home", provider) for side in ("main", "rewrite"))
        if main != ours:
            differ.append((provider, main, ours))
    assert differ == []
