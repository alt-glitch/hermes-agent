"""Run one `hermes` command line through `main` and through this tree, each on its own scratch root.

A side's root holds `h/` (HERMES_HOME), `u/` (HOME) and whatever the test seeds; the root's path is replaced by
`<ROOT>` in what comes back, so the two sides compare as text. Both sides get the same capture environment
(no colour, fixed width, UTC) plus the test's own variables.
"""

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from main_tree import CHECKOUT, environment, hermes

NEW = Path(sys.executable).parent / "hermes"
REPO = Path(__file__).resolve().parents[2]
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC",
           "PATH": "/usr/bin:/bin"}


class Ran(NamedTuple):
    out: str
    err: str
    code: int


def run(side: str, argv: list[str], root: Path, environ: Mapping[str, str] | None = None, *,
        stdin: str | None = None, timeout: float = 120) -> Ran:
    """`hermes ARGV` on *side* ("main" or "new") with *root*'s home; stdout, stderr and the exit code."""
    (root / "h").mkdir(parents=True, exist_ok=True)
    (root / "u").mkdir(parents=True, exist_ok=True)
    env = dict(CAPTURE, HOME=str(root / "u"), HERMES_HOME=str(root / "h"), **(environ or {}))
    if side == "new":
        command, cwd = [str(NEW), *argv], REPO
    else:
        assert CHECKOUT is not None
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, input=stdin, stdin=None if stdin is not None else
                          subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False)
    return Ran(done.stdout.replace(str(root), "<ROOT>"), done.stderr.replace(str(root), "<ROOT>"), done.returncode)


def tree(root: Path) -> dict[str, bytes | None]:
    """Every directory (None) and file (its bytes) under *root*, by path relative to it."""
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(root):
        base = Path(dirpath)
        found.update({str((base / d).relative_to(root)): None for d in dirs})
        found.update({str((base / f).relative_to(root)): (base / f).read_bytes() for f in files})
    return found
