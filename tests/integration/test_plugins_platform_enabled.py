"""(API 1.6) A plugin platform the plugin itself switches on, and its home channel default.

`main`'s mobile connector turns its send-only `push` platform on when the relay settings are in the environment
or when a phone was paired through `/pair` (a file the plugin keeps: `env_enablement_fn`), and seeds the home
channel from `HERMES_MOBILE_PUSH_HOME_CHANNEL`, else `device`. The rows here go through the gateway's own readers
(`platform_settings`, the enabled check and the home list the gateway and the desktop use).
"""

import asyncio
import json
from pathlib import Path

import pytest
from ruamel.yaml import YAML
from tests.integration.waiting import until_async

from hermes.core.home import Home
from hermes.gateway import platform_fields
from hermes.gateway.config import platform_settings
from hermes.gateway.process.assembly import start, stop
from hermes.plugins import Plugins
from hermes.plugins.bindings.gateway import PluginPlatformSpec, platform_specs

MANIFEST = """\
[plugin]
id = "pushy"
name = "Pushy"
version = "1.0.0"
api = "{api}"

[[platform]]
name = "pushy"
label = "Pushy"
factory = "adapter:make"
env = ["PUSHY_RELAY_URL"]
enabled = "adapter:{enabled}"
home_env = "PUSHY_HOME"
home = "device"
"""

ADAPTER = '''\
def paired(plugin):
    return (plugin.data_dir / "pairing.json").is_file()


def broken(plugin):
    raise RuntimeError("pairing store unreadable")


def truthy(plugin):
    return "yes"


def make(setup):
    import json
    from hermes_plugin.platform import Fatal

    (setup.plugin.data_dir / "made.json").write_text(json.dumps({"token": setup.token, "home": setup.home_channel}))
    raise Fatal("stand-in: the adapter's setup was recorded")
'''


def _home(tmp_path: Path, *, enabled: str = "paired", api: str = "1.6", config: str = "") -> Home:
    root = tmp_path / "home"
    plugin = root / "plugins" / "pushy"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST.format(api=api, enabled=enabled))
    (plugin / "adapter.py").write_text(ADAPTER)
    (root / "config.yaml").write_text("plugins:\n  enabled: [pushy]\n" + config)
    return Home.at(root)


def _spec(home: Home) -> PluginPlatformSpec:
    plugins = Plugins.open(home, {})
    specs, clashes = platform_specs(plugins, frozenset())
    assert clashes == [] and [s.name for s in specs] == ["pushy"]
    return specs[0]


def _settings(home: Home, spec: PluginPlatformSpec, environ: dict[str, str]):
    tree = YAML(typ="safe").load((home.path / "config.yaml").read_text()) or {}
    return platform_settings(tree, tree, environ, spec.name, spec.env, spec.env_prefix, home_env=spec.home_env,
                             home_default=spec.home_default, requires=spec.requires, switched_on=spec.switched_on,
                             home=spec.home)


def _pair(home: Home) -> None:
    data = home.path / "plugin-data" / "pushy"
    data.mkdir(parents=True, exist_ok=True)
    (data / "pairing.json").write_text("{}")


def test_a_paired_platform_is_on_without_its_variables_and_homes_on_the_constant(tmp_path: Path) -> None:
    home = _home(tmp_path)
    spec = _spec(home)
    assert _settings(home, spec, {}) is None                  # neither the relay variable nor a pairing
    assert not platform_fields.enabled(spec, {}, {})
    _pair(home)
    on = _settings(home, spec, {})
    assert on is not None and on.home_channel is not None and str(on.home_channel.chat_id) == "device"
    assert platform_fields.enabled(spec, {}, {})
    assert platform_fields.platform_homes([spec], {}, {}) == {"pushy": "Home"}
    named = _settings(home, spec, {"PUSHY_HOME": "phone-1"})   # the variable wins over the constant
    assert named is not None and named.home_channel is not None and str(named.home_channel.chat_id) == "phone-1"
    unpaired = _home(tmp_path / "unpaired")
    by_env = _settings(unpaired, _spec(unpaired), {"PUSHY_RELAY_URL": "https://relay.example"})
    assert by_env is not None                                  # the variables still turn it on, as before


def test_config_off_wins_over_a_pairing(tmp_path: Path) -> None:
    home = _home(tmp_path, config="pushy:\n  enabled: false\n")
    _pair(home)
    assert _settings(home, _spec(home), {}) is None


@pytest.mark.parametrize("enabled", ["broken", "truthy"])
def test_only_a_plain_true_switches_it_on(tmp_path: Path, enabled: str) -> None:
    home = _home(tmp_path, enabled=enabled)
    _pair(home)
    assert _settings(home, _spec(home), {}) is None


def test_the_keys_need_api_1_6(tmp_path: Path) -> None:
    home = _home(tmp_path, api="1.5")
    entry = Plugins.open(home, {}).entry("pushy")
    assert entry is not None and entry.manifest is None
    assert any("platform[0]" in problem and '1.6' in problem for problem in entry.problems), entry.problems


@pytest.mark.parametrize("paired", [True, False])
def test_the_gateway_starts_a_paired_platform_with_no_token_and_its_home(tmp_path: Path, paired: bool) -> None:
    """Through the gateway's own start: a paired platform's factory is reached with no token (the relay variables
    are unset) and the constant home; an unpaired one is not started at all."""
    home = _home(tmp_path)
    if paired:
        _pair(home)
    tree = YAML(typ="safe").load((home.path / "config.yaml").read_text()) or {}
    environ = {"HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
    made = home.path / "plugin-data" / "pushy" / "made.json"

    async def scenario() -> None:
        running = await start(home, environ, tree, tree)
        try:
            if paired:
                await until_async(made.is_file, timeout=10)
        finally:
            async with asyncio.timeout(10):
                await stop(running)

    asyncio.run(scenario())
    if paired:
        assert json.loads(made.read_text()) == {"token": "", "home": "device"}
    else:
        assert not made.exists()
