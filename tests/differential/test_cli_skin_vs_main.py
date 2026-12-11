"""`hermes skin`, differential: one sequence of skin commands through main and through new code, each
on its own home. After every command stdout, stderr and the exit code must be identical, and at the
end the profile's `skins/` files byte for byte and config.yaml's data (main stamps a version on
every write: an intended difference)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
pytestmark = requires_main

STEPS = [["skin"], ["skin", "use", "ares"], ["skin", "list"], ["skin", "set", "ui_tool", "#00FFFF"],
         ["skin", "list"], ["skin", "set", "ui_tool", "zz"], ["skin", "set", "ui_accent", "#112233"],
         ["skin", "set", "ui_tool", "#000000", "--skin", "mono"], ["skin", "use", "nosuch"],
         ["skin", "set", "banner_title", "#ABCDEF"], ["skin", "list"]]
OWN_SKIN = "name: mine\ndescription: my own\ncolors:\n  ui_tool: '#010203'\n"


def run(argv: list[str], root: Path, new: bool) -> tuple[str, str, int]:
    env = dict(CAPTURE, HOME=str(root / "u"), HERMES_HOME=str(root / "h"))
    if new:
        command, cwd = [str(NEW), *argv], Path(__file__).resolve().parents[2]
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    return done.stdout.replace(str(root), "<ROOT>"), done.stderr.replace(str(root), "<ROOT>"), done.returncode


def settings(home: Path) -> dict:
    from hermes.core.config.yaml import parse

    data = parse((home / "config.yaml").read_text()) if (home / "config.yaml").exists() else {}
    data.pop("_config_version", None)
    return data


@pytest.mark.parametrize("own", [False, True], ids=["builtins", "own-skin-file"])
def test_skin_commands_match_main(own: bool, tmp_path: Path) -> None:
    roots = {side: tmp_path / side for side in ("new", "old")}
    for root in roots.values():
        (root / "u").mkdir(parents=True)
        (root / "h" / "skins").mkdir(parents=True)
        if own:
            (root / "h" / "skins" / "mine.yaml").write_text(OWN_SKIN)
    steps = [["skin", "use", "mine"], ["skin", "set", "ui_ok", "#0A0B0C"], *STEPS] if own else STEPS
    for argv in steps:
        assert run(argv, roots["new"], True) == run(argv, roots["old"], False), argv
    files = {side: {p.name: p.read_bytes() for p in (root / "h" / "skins").iterdir()} for side, root in roots.items()}
    assert files["new"] == files["old"]
    assert settings(roots["new"] / "h") == settings(roots["old"] / "h")
