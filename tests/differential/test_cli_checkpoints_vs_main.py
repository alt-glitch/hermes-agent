"""Run the checkpoint commands against two copies of the same real rollback history."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

from hermes.agent.checkpoints import CheckpointStore, status

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")


def _run(home: Path, command: str, reply: str) -> tuple[int, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC"}
    if home.name == "main":
        argv = [str(launcher()), str(main_hermes())]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home.parent))
    else:
        argv = [str(NEW)]
        env.update(HERMES_HOME=str(home))
    result = subprocess.run([*argv, "checkpoints", *command.split()], text=True, capture_output=True,
                            env=env, input=reply, timeout=60)
    assert "Traceback" not in result.stderr
    return result.returncode, result.stdout.replace(str(home), "HOME")


def _seed(home: Path) -> None:
    base = home / "checkpoints"
    store = CheckpointStore(base, os.environ)
    for n, project in enumerate(("live", "gone", "expired")):
        work = home.parent / project
        work.mkdir()
        (work / "book").write_text(f"draft {n}")
        assert store.take(work, "before edit")
        key = next(p.hash for p in status(store).projects if p.workdir == str(work))
        metadata = base / "store" / "projects" / f"{key}.json"
        fields = json.loads(metadata.read_text())
        fields["last_touch"] = time.time() - (n + 1) ** 2 * 86400 - 3600
        metadata.write_text(json.dumps(fields))
        if project == "gone":
            work.rename(home.parent / "moved")
    legacy = base / "legacy-20240101"
    legacy.mkdir()
    (legacy / "history").write_bytes(b"x" * 4096)
    shadow = base / "shadow"
    shadow.mkdir()
    (shadow / "HEAD").write_text("ref: refs/heads/master")
    (shadow / "HERMES_WORKDIR").write_text(str(home.parent / "missing"))


def _contents(home: Path) -> tuple[bool, list[str], list[str]]:
    store = CheckpointStore(home / "checkpoints", os.environ)
    if not store.base.exists():
        return False, [], []
    return True, sorted(p.name for p in store.base.iterdir()), [p.workdir for p in status(store).projects]


@pytest.mark.parametrize("steps", [
    [("", "", 0), ("list --limit 1", "", 0), ("status --limit 0", "", 0),
     ("clear-legacy", "", 1), ("clear-legacy", "yes\n", 0), ("clear-legacy -f", "", 0),
     ("clear", "n\n", 1), ("clear", "y\n", 0), ("clear", "", 0), ("", "", 0)],
    [("prune", "", 1), ("prune", "no\n", 1), ("prune --keep-orphans", "", 0),
     ("prune --retention-days 0 --max-size-mb 0", "yes\n", 0), ("status", "", 0), ("prune", "", 0)],
    [("prune --force", "", 0), ("list", "", 0), ("clear-legacy --force", "", 0), ("clear -f", "", 0)],
])
def test_same_previews_results_and_surviving_history(tmp_path: Path, steps: list[tuple[str, str, int]]) -> None:
    main, new = tmp_path / "main", tmp_path / "new"
    _seed(main)
    shutil.copytree(main, new)
    for command, reply, code in steps:
        before = _contents(new)
        expected = _run(main, command, reply)
        assert expected[0] == code, (command, expected)
        assert _run(new, command, reply) == expected, command
        assert _contents(new) == _contents(main)
        if code == 1:
            assert _contents(new) == before
