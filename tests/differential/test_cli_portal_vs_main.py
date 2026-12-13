"""`hermes portal`, differential: `open` and the one-shot setup that bare `portal` and `login` run, through `main`
and through this build. The network is a proxy on a closed local port, so the sign-in fails the same way on both
sides; no browser is on PATH, so `open` cannot launch one on either."""

import shutil
from pathlib import Path

import pytest
from cli_pair import run
from main_tree import requires_main

pytestmark = requires_main
DEAD_PROXY = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}


def _both(tmp_path: Path, argv: list[str]) -> list[tuple[str, str, int]]:
    results = []
    for side in ("main", "new"):
        root = tmp_path / side
        (root / "bin").mkdir(parents=True)
        for tool in ("realpath", "dirname"):   # main's launcher script needs them
            (root / "bin" / tool).symlink_to(shutil.which(tool) or tool)
        ran = run(side, argv, root, {"PATH": str(root / "bin"), **DEAD_PROXY}, timeout=180)
        results.append((ran.out, ran.err, ran.code))
    return results


def test_open_matches_main(tmp_path: Path) -> None:
    theirs, ours = _both(tmp_path, ["portal", "open"])
    assert ours == theirs


@pytest.mark.xfail(strict=True, reason="the setup wizard's portal flow ends differently: main says 'Portal setup "
                                       "complete.' after a failed sign-in and asks no sharing question without a "
                                       "terminal; ours stops at the failure and says the question stays unanswered")
@pytest.mark.parametrize("argv", [["portal"], ["portal", "login"]], ids=" ".join)
def test_one_shot_setup_matches_main(argv: list[str], tmp_path: Path) -> None:
    theirs, ours = _both(tmp_path, argv)
    assert ours == theirs
