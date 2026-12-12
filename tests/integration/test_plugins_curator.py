"""A report observer is a versioned opt-in, independent of model-provider contributions."""

from contextlib import closing
from pathlib import Path

import pytest
from hermes_plugin import API_VERSION, ApiVersion, ManifestError, parse_manifest
from hermes_plugin import hooks as events

from hermes.core.home import Home
from hermes.plugins import Plugins

PLUGIN = '''[plugin]
id = "observer"
name = "Report observer"
api = "{api}"
version = "1.0"

[[hook]]
event = "{event}"
handler = "observe:finished"
'''


@pytest.mark.parametrize("api", ["1.0", "1.1", "1.2"])
def test_old_observers_still_load_but_must_opt_in_to_the_new_event(tmp_path: Path, api: str) -> None:
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: [observer]\n")
    folder = tmp_path / "plugins/observer"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(PLUGIN.format(api=api, event="session.end"))
    (folder / "observe.py").write_text("def finished(event, plugin):\n    plugin.data_dir.joinpath('seen').touch()\n")
    with closing(Plugins.open(Home.at(tmp_path), {})) as plugins:
        assert [e.id for e in plugins.enabled] == ["observer"]
        assert not plugins.hooks().wants("curator.end")
        plugins.hooks().fire("session.end", events.SessionEnd("synthetic", "closed"))
    assert len(list(tmp_path.rglob("seen"))) == 1
    with pytest.raises(ManifestError, match=r'requires api = "1\.3"'):
        parse_manifest(PLUGIN.format(api=api, event="curator.end"))


def test_curator_event_is_a_typed_notification() -> None:
    plugin = parse_manifest(PLUGIN.format(api="1.3", event="curator.end"))
    assert API_VERSION.loads(plugin.api) and not ApiVersion(1, 2).loads(plugin.api)
    assert plugin.hooks[0].event == "curator.end"
    assert events.EVENTS["curator.end"] == (events.CuratorEnd, events.NOTIFY)
