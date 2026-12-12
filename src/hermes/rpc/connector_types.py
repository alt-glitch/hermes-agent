"""Hosted apps in one profile. A change names the exact account the user reviewed."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorAccount:
    connector: str
    connection_id: str
    alias: str | None
    label: str
    status: str
    retired: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorInfo:
    slug: str
    name: str
    description: str
    category: str
    connected: bool
    enabled: bool
    status: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorQuery:
    public: bool = False
    """Request the public directory if this profile has no account yet."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorList:
    access: Literal["disabled", "sign_in", "setup", "ready"]
    connectors: tuple[ConnectorInfo, ...]
    accounts: tuple[ConnectorAccount, ...]
    notice: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorRef:
    connector: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectApp(ConnectorRef):
    alias: str | None = None
    repair: ConnectorAccount | None = None
    setup: bool = False
    """The user agreed to provision an account for this profile."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorWatch(ConnectorRef):
    connection_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorProgress:
    state: Literal["connected", "pending", "failed"]
    connection_id: str | None = None
    url: str | None = None
    detail: str = ""
    retry_seconds: float = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorAccountRef:
    before: ConnectorAccount


@dataclass(frozen=True, slots=True, kw_only=True)
class RenameConnector(ConnectorAccountRef):
    alias: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorTool:
    slug: str
    name: str
    description: str
    facet: str
    disabled: bool
    locked: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorTools:
    tools: tuple[ConnectorTool, ...]
    revision: str
    enabled: bool
    locked: bool
    notice: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorToggle:
    kind: Literal["connector"]
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorFilter:
    kind: Literal["tools"]
    disabled: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorPolicy(ConnectorRef):
    revision: str
    change: ConnectorToggle | ConnectorFilter
