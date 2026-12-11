"""`hermes insights`, differential: the synthetic history of `tests/integration/test_services_insights.py`
through `main` and through new code, each on its own copy of the home, with the network off for
`main` (the rewrite never asks it: prices come from the bundled table and the catalogs cached in the
home). stdout and the exit code must be identical.

`main` lists tools of equal count in an order that changes run to run (set iteration); the history
has such a tie (`skill_view` and `terminal`, 2 calls each), so rows of one count compare as a set.
"""

from __future__ import annotations

import itertools
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main
from tests.integration.test_services_insights import WIDE, build

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
pytestmark = requires_main
FORMS = [WIDE, [], ["--days", "7"], [*WIDE, "--source", "cli"], [*WIDE, "--source", "telegram"],
         [*WIDE, "--source", "slack"]]
_TOOL_ROW = re.compile(r"^  (\S+) +([\d,]+) +[\d.]+%$")


def run(argv: list[str], home: Path, new: bool) -> tuple[str, int]:
    env = dict(CAPTURE, HOME=str(home.parent), HERMES_HOME=str(home), HERMES_NO_UPDATE_CHECK="1")
    if new:
        command, cwd = [str(NEW), "insights", *argv], Path(__file__).resolve().parents[2]
    else:
        base = environment()
        command = ["unshare", "-rn", "--map-current-user", str(hermes()), "insights", *argv]
        cwd = CHECKOUT
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    return done.stdout, done.returncode


def ties_as_sets(text: str) -> list[object]:
    """The page's lines, with each run of tool rows of one count as a set."""
    lines: list[object] = []
    for tied, group in itertools.groupby(text.splitlines(), key=lambda line: (m := _TOOL_ROW.match(line)) and m[2]):
        rows = list(group)
        lines += [frozenset(rows)] if tied else rows
    return lines


@pytest.mark.parametrize("argv", FORMS, ids=" ".join)
def test_insights_matches_main(argv: list[str], tmp_path: Path) -> None:
    ours = tmp_path / "new" / "h"
    build(ours, malformed_call=False)
    theirs = tmp_path / "old" / "h"
    shutil.copytree(ours.parent, theirs.parent)
    new, old = run(argv, ours, new=True), run(argv, theirs, new=False)
    assert new[1] == old[1] == 0
    assert ties_as_sets(new[0]) == ties_as_sets(old[0])
