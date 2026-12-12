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


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginList:
    plugins: tuple[PluginInfo, ...]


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
