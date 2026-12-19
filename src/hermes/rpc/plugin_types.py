"""Profile plugin management. Inspection and listing never execute a plugin."""

from dataclasses import dataclass
from typing import Literal

from hermes.rpc.transport.codec import Json


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginSetting:
    key: str
    label: str
    description: str
    type: Literal["string", "integer", "number", "boolean", "list", "secret"]
    choices: tuple[Json, ...]
    value: Json
    """The configured value or default. A secret only reports presence."""
    env: str
    has_value: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginInfo:
    id: str
    name: str
    description: str
    version: str
    source: str
    state: str
    enabled: bool
    compatible: bool
    revision: str
    """Pass this back to confirm the reviewed plugin is still the one being changed."""
    problems: tuple[str, ...]
    tools: tuple[str, ...]
    capabilities: tuple[str, ...]
    settings: tuple[PluginSetting, ...]
    desktop_page: str = ""
    """The label of the plugin's desktop half (`[[page]] surface = "desktop"`; `plugins.page` returns its
    source); "" when it has none."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginList:
    plugins: tuple[PluginInfo, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchPlugins:
    query: str = ""
    tier: Literal["all", "included", "official", "verified", "community"] = "all"
    page: int = 1
    limit: int = 12


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginOffer:
    id: str
    title: str
    description: str
    tier: str
    category: str
    version: str
    maintainer: str
    tools: tuple[str, ...]
    repository: str
    subdir: str
    ref: str
    """Catalog commit, empty for a port already included in this release."""
    image: str = ""
    """The catalogue's card art (an https URL), empty when it has none."""
    docs_url: str = ""
    screenshots: tuple[str, ...] = ()
    unavailable: str = ""
    """Why this version cannot install it (a plugin left out of this release), in one plain sentence; "" otherwise."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginMatches:
    plugins: tuple[PluginOffer, ...]
    total: int


@dataclass(frozen=True, slots=True, kw_only=True)
class EnablePlugin:
    plugin: str
    enabled: bool
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginSettings:
    plugin: str
    values: dict[str, Json]


@dataclass(frozen=True, slots=True, kw_only=True)
class RemovePlugin:
    plugin: str
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginRef:
    plugin: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DesktopPage:
    """An enabled plugin's desktop half: one ES module, loaded in the Desktop's plugin frame after the person
    approved this exact `sha256` (the same consent as a module in `desktop-plugins/`)."""
    plugin: str
    label: str
    source: str
    sha256: str


@dataclass(frozen=True, slots=True, kw_only=True)
class InspectPlugin:
    source: str
    ref: str = ""
    """Optional full commit id to inspect for a Git source."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallPlugin:
    source: str
    revision: str
    enabled: bool
    ref: str = ""
