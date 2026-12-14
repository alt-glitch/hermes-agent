"""Plugin platforms as gateway `PlatformSpec` rows.

The row is data (name, label, the variables that turn it on), so a gateway with a plugin platform that is not
configured imports nothing of the plugin, unless the platform declares `enabled` (API 1.6): then the plugin's
`enabled(plugin)` is asked, under a 2 s deadline, whenever its variables are not set. When the platform is
configured, the gateway calls `load()`; the plugin is activated, its factory is handed a `PlatformSetup`, and what
it returns is an adapter of the same contract the built-in platforms implement. A plugin may not take a built-in
platform's name (`main`'s c19dd99597: a plugin re-registered `telegram` and waived its allowlists).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hermes.gateway.adapter import Fatal, PlatformSpec
from hermes.plugins.installation import fetch
from hermes.plugins.runtime.discover import port_of

if TYPE_CHECKING:
    from hermes_plugin import Platform

    from hermes.core.home import Home
    from hermes.gateway.adapter import Adapter, Factory
    from hermes.gateway.config import PlatformSettings
    from hermes.plugins.runtime.host import Entry, Plugins


_ENABLED_DEADLINE = 2.0   # seconds for a platform's `enabled(plugin)`: it reads the plugin's own files


@dataclass(frozen=True, slots=True)
class PluginPlatformSpec(PlatformSpec):
    plugin: str = ""
    loader: Callable[[], Factory] | None = field(default=None, compare=False, repr=False)

    def load(self) -> Factory:
        assert self.loader is not None
        return self.loader()


def _setup_env(entry: Entry, name: str) -> tuple[str, ...]:
    """The Home Assistant port kept the existing HASS_* settings. An id alone grants no access."""
    if (entry.id, name) != ("homeassistant", "homeassistant"):
        return ()

    shipped = port_of(entry.id)
    try:
        if shipped and (shipped == entry.path or fetch.digest(shipped) == fetch.digest(entry.path)):
            return ("HASS_TOKEN", "HASS_URL")
    except (OSError, fetch.FetchError):
        pass
    return ()


def platform_specs(plugins: Plugins, builtin: frozenset[str]) -> tuple[tuple[PluginPlatformSpec, ...], list[str]]:
    specs: list[PluginPlatformSpec] = []
    clashes: list[str] = []
    taken = set(builtin)
    for entry, platform in plugins.each_enabled(lambda m: m.platforms):
        if platform.name in taken:
            clashes.append(f"{entry.id}: platform {platform.name} is not offered: that name is taken")
            continue
        taken.add(platform.name)
        specs.append(PluginPlatformSpec(
            name=platform.name, label=platform.label, factory=f"plugin:{entry.id}",
            env_prefix=platform.name.upper().replace("-", "_"), env=platform.env, plugin=entry.id,
            setup_env=_setup_env(entry, platform.name), home_env=platform.home_env or None,
            home=platform.home or None,
            switched_on=(lambda e=entry.id, p=platform: _switched_on(plugins, e, p)) if platform.enabled else None,
            loader=lambda e=entry.id, p=platform: _factory(plugins, e, p)))
    return tuple(specs), clashes


def _switched_on(plugins: Plugins, plugin_id: str, platform: Platform) -> bool:
    """The plugin's `enabled(plugin)`: only a plain True turns the platform on; a failure, a timeout or any other
    answer leaves it off (logged once by the call boundary)."""
    assert platform.enabled is not None
    try:
        handle = plugins.activation(plugin_id).handle
    except KeyError:   # no longer usable (removed or broken since the gateway read the list)
        return False
    return plugins.call(plugin_id, platform.enabled, handle, deadline=_ENABLED_DEADLINE) is True


def _factory(plugins: Plugins, plugin_id: str, platform: Platform) -> Factory:
    def build(settings: PlatformSettings, home: Home) -> Adapter:
        from hermes_plugin.platform import PlatformSetup

        from hermes.plugins.runtime.call import Failed

        handle = plugins.activation(plugin_id).handle
        # The plugin is handed its credentials as text (the SDK cannot know the kernel's `Secret`):
        # from here they are the plugin's to put on its wire.
        setup = PlatformSetup(name=settings.name, plugin=handle,
                              token=settings.token.reveal() if settings.token else "",
                              api_key=settings.api_key.reveal() if settings.api_key else "",
                              home_channel=settings.home_channel.chat_id if settings.home_channel else "",
                              extra=dict(settings.extra), secrets=dict(settings.secrets))
        made: Any = plugins.call(plugin_id, platform.factory, setup)
        if isinstance(made, Failed):
            raise Fatal(f"plugin {plugin_id} could not start {platform.label}: {made.reason}")
        return made

    return build
