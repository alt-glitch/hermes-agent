"""The catalog's default plugins on a home both builds open (`main`'s `hermes_cli/default_plugins.py`).

The way back: a home this build gave its defaults is one `main` still owes its own copy of each (the profile names
the plugin, but `main` has no folder for it and no record of giving it), so `main`'s next default pass installs it.
The way forward: a home `main` gave a default keeps it as `main` left it (its folder loads through the port).
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

from ruamel.yaml import YAML
from tests.differential.main_tree import launcher, requires_main
from tests.e2e.test_plugins_defaults import CONNECTOR, listed, start

pytestmark = requires_main

MAINS_PLUGIN = Path("/home/dev/workspaces/_refs/repos/hermes-official-plugins") / CONNECTOR

# `main`'s own verdict on one home: what it recorded, and whether its default pass counts the connector as there.
VERDICT = """
import json, os, sys
from pathlib import Path
from hermes_cli.default_plugins import _recorded, _settled
from hermes_cli.plugin_catalog import get_catalog_entry
home = Path(os.environ["HERMES_HOME"])
print(json.dumps({"recorded": sorted(_recorded(home)), "settled": _settled(home, get_catalog_entry(sys.argv[1]))}))
"""


def mains_verdict(home: Path) -> dict:
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(home))
    done = subprocess.run([str(launcher()), "python", "-c", VERDICT, CONNECTOR], env=env, capture_output=True,
                          text=True, timeout=180, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_main_still_installs_its_own_copy_on_a_home_this_build_gave_the_default(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    start(home, tmp_path)
    assert listed(home)[CONNECTOR] == "enabled"
    assert mains_verdict(home) == {"recorded": [], "settled": False}


def test_a_home_main_gave_the_default_is_left_as_main_left_it(tmp_path: Path) -> None:
    home = tmp_path / "home"
    shutil.copytree(MAINS_PLUGIN, home / "plugins" / CONNECTOR, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (home / "config.yaml").write_text(f"plugins:\n  enabled:\n  - {CONNECTOR}\n"
                                      f"_default_plugins_installed:\n- {CONNECTOR}\n")
    before = (home / "config.yaml").read_bytes()
    start(home, tmp_path)
    assert (home / "config.yaml").read_bytes() == before
    assert listed(home)[CONNECTOR] == "enabled"   # main's folder, loaded through the port
    assert mains_verdict(home)["settled"] is True
    assert YAML(typ="safe").load(before)["_default_plugins_installed"] == [CONNECTOR]
