"""Bot Mode's roster section of a Bot Chat's system prompt against `main`'s (`bots/roster_probe._build_section`).

Installs made with this tree's `hermes profile create` (so both builds see the same live profiles), with
`profile.yaml` files as the Desktop writes them (`ui_meta.hermes-bots` with a title, `display_name`,
`description`), registered peers in the root's config.yaml, a display name equal to the title or the folder id
and a description past the 160-character role line, and an install no profile of which is Bot-Mode-managed (no
section). Every profile's section must be `main`'s, byte for byte.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.home import Home
from hermes.tools.bots.roster import Roster

HERMES = Path(sys.executable).with_name("hermes")
pytestmark = requires_baseline

MAIN = """
import json, sys
from pathlib import Path
from bots.roster_probe import _build_section
print(json.dumps({home: _build_section(Path(home)) for home in json.load(sys.stdin)}))
"""


def _install(root: Path, profiles: dict[str, str], peers: bool) -> list[Path]:
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(root)}
    homes = [root]
    for name in profiles:
        if name == "default":
            continue
        done = subprocess.run([str(HERMES), "profile", "create", name], env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        homes.append(root / "profiles" / name)
    for name, text in profiles.items():
        if text:
            home = root if name == "default" else root / "profiles" / name
            (home / "profile.yaml").write_text(text)
    if peers:
        (root / "config.yaml").write_text("bot_peers:\n  spark:\n    url: http://spark.lan:8377\n  attic: {}\n")
    return homes


BOT = "ui_meta:\n  hermes-bots:\n    title: {title}\n"
CASES = {
    "managed": ({"default": BOT.format(title="Chief of staff") + "description: Runs the day.\n",
                 "researcher": BOT.format(title="Researcher") + "display_name: Ada\ndescription: Finds   sources.\n",
                 "scribe": "display_name: Scribe\n", "plain": ""}, True),
    "names": ({"default": BOT.format(title="Lead") + "display_name: lead\n",
               "ops": "display_name: OPS\ndescription: " + "Keeps the lights on. " * 12 + "\n"}, False),
    "unmanaged": ({"default": "display_name: Maia\n", "other": ""}, True),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_section_is_mains(tmp_path: Path, case: str) -> None:
    profiles, peers = CASES[case]
    homes = _install(tmp_path / "root", profiles, peers)
    main = run_baseline(MAIN, [str(h) for h in homes])
    for home in homes:
        ours = Roster.of(Home.at(home)).section()
        assert ours == main[str(home)], (case, home.name)
    assert (main[str(homes[0])] == "") is (case == "unmanaged")
    assert json.dumps(main)  # a section is plain text
