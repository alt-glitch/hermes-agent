"""A fresh process after the user broke `config.yaml` runs on their last good settings, as `main` does.

`main` keeps the bytes of each config that parsed as `backups/config/config.yaml.good.<stamp>` (de2d6a1b93,
#31188: falling back to the defaults dropped every override, `approvals.deny` included) and a later process that
cannot parse the file reads that copy. Both trees: a command on a good file, the file broken, the same command
again. The second answer and the kept copy must be the same in both. Skipped without `HERMES_MAIN`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from main_tree import CHECKOUT, hermes, launcher, requires_main

ROOT = Path(__file__).resolve().parents[2]
pytestmark = requires_main

GOOD = "model: first/one\napprovals:\n  deny:\n    - rm -rf /\n"
BROKEN = "model: [unclosed\n"


def _run(tree: str, home: Path, account: Path, argv: list[str]) -> tuple[int, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(account), "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8",
           "TZ": "UTC", "HERMES_HOME": str(home)}
    if tree == "main":
        env["BENCH_HOME"] = str(home)
        cmd = [str(launcher()), str(hermes()), *argv]
    else:
        cmd = [str(ROOT / ".venv/bin/python"), str(ROOT / ".venv/bin/hermes"), *argv]
    done = subprocess.run(cmd, check=False, env=env, capture_output=True, text=True, timeout=120,
                          cwd=CHECKOUT if tree == "main" else ROOT)
    return done.returncode, done.stdout


@pytest.mark.parametrize("argv", [["config", "get", "model"], ["config", "get", "approvals.deny"]])
def test_a_broken_config_falls_back_to_the_last_good_copy(argv: list[str], tmp_path: Path) -> None:
    account = tmp_path / "account"
    account.mkdir()
    seen = {}
    for tree in ("main", "new"):
        home = tmp_path / tree
        home.mkdir()
        (home / "config.yaml").write_text(GOOD, encoding="utf-8")
        first = _run(tree, home, account, argv)
        kept = sorted((home / "backups" / "config").glob("config.yaml.good.*"))
        assert [p.read_text(encoding="utf-8") for p in kept] == [GOOD], tree
        (home / "config.yaml").write_text(BROKEN, encoding="utf-8")
        second = _run(tree, home, account, argv)
        assert first == second, (tree, first, second)  # the good settings, not the defaults
        assert len(list((home / "backups" / "config").glob("config.yaml.good.*"))) == 1, tree
        seen[tree] = second
    assert seen["main"] == seen["new"]
