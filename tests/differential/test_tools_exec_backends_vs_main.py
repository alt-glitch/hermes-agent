"""The terminal tool answers what `main`'s answers on the docker backend and the ssh backend.

One scripted conversation (a cd and an export that persist, exit codes, a missing command, a timeout, working
directories, stderr, non-ASCII output) runs through `main`'s terminal handler and through ours, each side with
the same `terminal:` block in its own home: the same image (`hermes-conformance-sshd:1`), the same sshd container
on a loopback port. (Singularity is not compared here: `main` moved it out of core into an installable plugin,
and its core refuses `backend: singularity`.) Results are compared as JSON with
host paths masked. Each side's sandbox is gone at the end (the rig sweeps what either left).
Where `main` is a race the step says so (`RACY`) and is compared by its lines as a set: `docker exec` and `ssh`
relay stdout and stderr apart and `main` reads them back on one pipe; the rewrite folds them on the far side,
so its order is the command's.
"""

import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main
from tests.integration.backends import rigs
from tests.integration.backends.rigs import Rig

from hermes.tools.exec.terminal import terminal

pytestmark = [pytest.mark.platforms("linux"), requires_main]

STEPS: list[tuple[str, dict[str, Any]]] = [
    ("cd-export", {"command": "mkdir -p sub && cd sub && export FOO=bar && touch made.txt"}),
    ("persisted", {"command": 'echo "$FOO"; basename "$PWD"; ls'}),
    ("exit-3", {"command": "echo out; exit 3"}),
    ("grep-1", {"command": "grep nothing /dev/null"}),
    ("not-found", {"command": "definitely_not_a_command_xyz"}),
    ("stderr", {"command": "echo a; echo b >&2"}),
    ("unicode", {"command": "printf 'na\\303\\257ve \\346\\225\\260\\346\\215\\256\\n'"}),
    ("timeout-124", {"command": "sleep 5", "timeout": 1}),
    ("workdir-ok", {"command": "pwd", "workdir": "/tmp"}),
    ("workdir-missing", {"command": "true", "workdir": "/no/such/dir"}),
    ("back-home", {"command": "cd ~ && pwd"}),
]

RACY = {"stderr"}

_MAIN = r'''
import json, os, sys
os.environ["HERMES_SESSION_ID"] = "diff-session"
from tools.terminal_tool import _handle_terminal
print(json.dumps([_handle_terminal(dict(args), task_id="diff-task") for _, args in json.load(sys.stdin)]))
'''


@pytest.fixture(scope="module")
def image() -> None:
    if not rigs.docker_ready():
        pytest.skip("docker or its daemon is not available")
    rigs.build_image()


@pytest.fixture(scope="module")
def sshd(image: None, tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, int, Path]]:
    with rigs.sshd(tmp_path_factory.mktemp("sshd")) as server:
        yield server


@pytest.fixture(params=["docker", "ssh"])
def rig(request: pytest.FixtureRequest, image: None, tmp_path: Path) -> Iterator[Rig]:
    made = {"docker": lambda: rigs.docker(tmp_path / "ours"),
            "ssh": lambda: rigs.ssh(tmp_path / "ours", request.getfixturevalue("sshd"))}
    (tmp_path / "ours").mkdir()
    built = made[request.param]()
    try:
        yield built
    finally:
        built.sweep(built)


def _ours(rig: Rig) -> list[str]:
    ctx = rig.context(session="diff-session")
    try:
        return [terminal(dict(args), ctx) for _, args in STEPS]
    finally:
        ctx.state.close()


def _main(rig: Rig, root: Path) -> list[str]:
    home, work = root / "home", root / "work"
    home.mkdir(parents=True)
    work.mkdir()
    (home / "config.yaml").write_text(f"terminal:\n  backend: {rig.name}\n{rig.config}", encoding="utf-8")
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(work), "PATH": f"{rig.path}{os.environ['PATH']}",
           "HOME": str(rig.tmp)}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], input=json.dumps(STEPS), capture_output=True,
                          text=True, env=env, timeout=900, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _mask(text: str, roots: list[Path]) -> Any:
    value = json.loads(text)
    for key in ("pid", "duration", "elapsed"):
        value.pop(key, None)
    if isinstance(value.get("output"), str):
        for root in roots:
            value["output"] = value["output"].replace(str(root), "$ROOT")
        # bash names the wrapper line a failing command sits on (main's wrapper and ours differ in length)
        value["output"] = re.sub(r"bash: line \d+:", "bash: line N:", value["output"])
    return value


def test_terminal_answers_as_main_on_the_backend(rig: Rig, tmp_path: Path) -> None:
    roots = [tmp_path]
    theirs = [_mask(t, roots) for t in _main(rig, tmp_path / "main")]
    rig.sweep(rig)                      # main's sandbox for this conversation, if its exit left one
    mine = [_mask(t, roots) for t in _ours(rig)]
    for (label, _), m, t in zip(STEPS, mine, theirs, strict=True):
        if label in RACY:
            assert m["output"] == "a\nb", m                # ours: the order the command wrote them
            m["output"] = t["output"] = sorted(t["output"].splitlines()) == ["a", "b"]
    differences = [f"{label}:\n  main: {json.dumps(t)[:500]}\n  ours: {json.dumps(m)[:500]}"
                   for (label, _), m, t in zip(STEPS, mine, theirs, strict=True) if m != t or list(m) != list(t)]
    assert not differences, f"the {rig.name} backend:\n" + "\n".join(differences)
