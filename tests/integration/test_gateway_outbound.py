"""One-off sends (`hermes.gateway.outbound.send`) to what only this tree has: a plugin's platform, a left-out
platform. The Telegram rows are proven against `main` in tests/differential/test_gateway_outbound_vs_main.py."""

import asyncio
import json
from pathlib import Path

from tests.integration.test_plugins_platform_enabled import ADAPTER, MANIFEST

from hermes.core.home import Home
from hermes.gateway import outbound


def _plugin_home(tmp_path: Path) -> Home:
    root = tmp_path / "home"
    plugin = root / "plugins" / "pushy"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST.format(api="1.6", enabled="paired"))
    (plugin / "adapter.py").write_text(ADAPTER)
    (root / "config.yaml").write_text("plugins:\n  enabled: [pushy]\n")
    return Home.at(root)


def test_a_plugin_platform_is_built_with_its_plugin_loaded(tmp_path: Path) -> None:
    """The plugin's factory runs while its plugin is open (its data folder is usable), with the profile's
    settings, and what it refuses with is the answer."""
    home = _plugin_home(tmp_path)
    environ = {"PUSHY_RELAY_URL": "https://relay.example"}
    sent = asyncio.run(outbound.send(home, environ, "pushy", "hi"))   # its home channel: the plugin's constant
    assert sent == outbound.Refused("plugin pushy could not start Pushy: Fatal: stand-in: the adapter's setup was "
                                    "recorded")
    assert json.loads((home.path / "plugin-data" / "pushy" / "made.json").read_text())["home"] == "device"
    named = asyncio.run(outbound.send(home, environ, "pushy:phone-1", "hi"))   # no target syntax: a name
    assert named == outbound.Refused("Could not resolve 'phone-1' on pushy. The plugin parser did not recognize it "
                                     "and no channel-directory entry matched.")


def test_a_left_out_platform_says_so_plainly(tmp_path: Path) -> None:
    """SPEC-v1 section 6 item 9: a platform this version does not ship is named as such; nothing is sent."""
    root = tmp_path / "home"
    root.mkdir()
    (root / "config.yaml").write_text("platforms:\n  feishu:\n    enabled: true\n")
    sent = asyncio.run(outbound.send(Home.at(root), {}, "feishu:oc_1", "hi"))
    assert isinstance(sent, outbound.Refused)
    assert sent.error.startswith("Feishu / Lark is not available in this version of Hermes")
    assert (root / "config.yaml").read_text() == "platforms:\n  feishu:\n    enabled: true\n"
