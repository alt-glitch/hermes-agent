"""A finished card's files as a worker leaves them: staged copies under the board's attachments folder
(`kanban/attachments.py` `preserve` rewrites each scratch path to its copy before the `completed` event is written),
read long after they were made. No network: `delivery/artifacts.chosen` against the gateway's media policy."""

import os
import time
from pathlib import Path

from hermes.core.home import Home
from hermes.core.media_delivery import Policy
from hermes.gateway.delivery import artifacts
from hermes.kanban.boards import Boards


def test_a_staged_copy_is_sent_however_old_even_under_strict_delivery(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "home")
    staged = Boards.at(home.root, {}).attachments("default", explicit=False) / "t_1234abcd" / "chart.png"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"\x89PNG\r\n\x1a\n")
    stray = tmp_path / "elsewhere" / "notes.pdf"
    stray.parent.mkdir()
    stray.write_bytes(b"%PDF-1.4")
    hours_ago = time.time() - 7200   # past the media policy's trust for recent files (600 s)
    for path in (staged, stray):
        os.utime(path, (hours_ago, hours_ago))
    environ = {"HOME": str(tmp_path / "user")}
    # By default any existing file that is not private may go (main's non-strict delivery): both are sent.
    assert artifacts.chosen([str(staged)], f"also wrote {stray}", "", home, Policy.parse({}, environ)) == [
        staged.resolve(), stray.resolve()]
    # Under strict delivery only trusted places: the board's staged copy still goes, however old.
    strict = Policy.parse({"strict": True}, environ)
    assert artifacts.chosen([str(staged)], f"also wrote {stray}", "", home, strict) == [staged.resolve()]
