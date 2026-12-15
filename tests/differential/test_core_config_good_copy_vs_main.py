"""A fresh process after the user broke `config.yaml` runs on their last good settings, as `main` does.

`main` keeps the bytes of each config that parsed as `backups/config/config.yaml.good.<stamp>` (de2d6a1b93,
#31188: falling back to the defaults dropped every override, `approvals.deny` included) and a later process that
cannot parse the file reads that copy. Both trees: a turn on a good file (`hermes -z`, the settings acted on), the
file broken, then `config get`. The answer and the kept copy must be the same in both.

`main` also keeps the copy from a command that only reads; this tree does not (REASONS, the good-copy row): a
read leaves the home as it found it. Skipped without `HERMES_MAIN`.
"""

import subprocess
from pathlib import Path

import pytest
from main_tree import CHECKOUT, hermes, launcher, requires_main
from tests.differential import oneshot

ROOT = Path(__file__).resolve().parents[2]
pytestmark = requires_main

DENY = "approvals:\n  deny:\n    - rm -rf /\n"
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


def _kept(home: Path) -> list[str]:
    return [p.read_text(encoding="utf-8") for p in sorted((home / "backups" / "config").glob("config.yaml.good.*"))]


@pytest.mark.parametrize("argv", [["config", "get", "model.default"], ["config", "get", "approvals.deny"]])
def test_a_broken_config_falls_back_to_the_last_good_copy(argv: list[str], tmp_path: Path) -> None:
    account = tmp_path / "account"
    account.mkdir()
    seen = {}
    for tree, side in (("main", "main"), ("new", "ours")):
        code, _out, _requests = oneshot.invoke(side, tmp_path, "hi", [{"text": "hello"}], DENY)
        assert code == 0, tree
        home = tmp_path / side / "home"
        good = (home / "config.yaml").read_text(encoding="utf-8")
        assert _kept(home) == [good], tree
        first = _run(tree, home, account, argv)
        (home / "config.yaml").write_text(BROKEN, encoding="utf-8")
        second = _run(tree, home, account, argv)
        assert first == second, (tree, first, second)  # the good settings, not the defaults
        assert _kept(home) == [good], tree
        seen[tree] = second
    assert seen["main"] == seen["new"]


def test_a_read_keeps_no_copy_here(tmp_path: Path) -> None:
    """The intended difference: `config get` and `config show` on a good file write nothing into the home."""
    account, home = tmp_path / "account", tmp_path / "home"
    account.mkdir()
    home.mkdir()
    (home / "config.yaml").write_text("model: first/one\n" + DENY, encoding="utf-8")
    before = sorted(p.relative_to(home) for p in home.rglob("*"))
    for argv in (["config", "get", "approvals.deny"], ["config", "show"]):
        assert _run("new", home, account, argv)[0] == 0
    assert sorted(p.relative_to(home) for p in home.rglob("*")) == before
    assert _run("main", home, account, ["config", "get", "approvals.deny"])[0] == 0
    assert _kept(home) == ["model: first/one\n" + DENY]  # `main` keeps it from a read
