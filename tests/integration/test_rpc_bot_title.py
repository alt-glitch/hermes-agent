"""An agent's role as main's Bot Mode gives it: the title in `profile.yaml` `ui_meta.hermes-bots.title` is the name the
roster shows and the name its messages are signed with (main bots/roster_probe._display_name: Bot Mode title, then
`display_name`, then the @handle), and renaming an agent that has one renames the title (main's Edit Profile,
plugins/hermes-bots/edit-profile-dialog.tsx `saveBotMeta`).
"""

from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.config import yaml
from hermes.core.home import Home, ProfileId
from hermes.tools.bots.roster import Roster


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = tmp_path / ".hermes"
    home.mkdir()
    return home


def _row(client: Client, name: str) -> dict[str, object]:
    return next(p for p in client.ok("profiles.list")["profiles"] if p["name"] == name)


def test_a_main_agents_title_is_its_name_and_renaming_it_renames_the_title(root: Path) -> None:
    with closing(Client(root)) as client:
        client.ok("profiles.create", {"name": "scribe"})
        client.ok("profiles.create", {"name": "plain"})
        meta = root / "profiles" / "scribe" / "profile.yaml"
        meta.write_text("display_name: Old Name\nui_meta:\n  hermes-bots:\n    title: Chief Editor  # role\n"
                        "_ui_meta_revisions: {hermes-bots: 3}\n")
        row = _row(client, "scribe")
        assert (row["display_name"], row["revision"]) == ("Chief Editor", 3)
        roster = Roster.of(Home.of(root, ProfileId.parse("scribe")))
        assert roster.display_name("scribe") == "Chief Editor"

        saved = client.ok("profiles.update", {"name": "scribe", "display_name": "Copy Chief"})
        assert (saved["display_name"], saved["revision"]) == ("Copy Chief", 4)
        fields = yaml.parse(meta.read_text())
        assert fields["ui_meta"]["hermes-bots"]["title"] == "Copy Chief"
        assert fields["display_name"] == "Old Name"   # main's `hermes profile rename` name, untouched
        assert Roster.of(Home.of(root, ProfileId.parse("scribe"))).display_name("scribe") == "Copy Chief"
        # A client still holding revision 3 reloads before it writes the agent's metadata.
        assert client.fails("profiles.update", {"name": "scribe", "revision": 3, "pinned": True}) == "conflict"

        cleared = client.ok("profiles.update", {"name": "scribe", "display_name": ""})
        assert cleared["display_name"] == "Old Name"   # no title: the next name in main's order

        plain = client.ok("profiles.update", {"name": "plain", "display_name": "Plain Jane"})
        assert plain["display_name"] == "Plain Jane"
        assert "hermes-bots" not in (root / "profiles" / "plain" / "profile.yaml").read_text()
