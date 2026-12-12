"""The profile's MCP servers. Listing one never opens a connection or returns its secrets."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True, kw_only=True)
class McpServer:
    name: str
    enabled: bool
    transport: str
    target: str
    oauth: bool
    signed_in: bool
    include: tuple[str, ...] | None
    exclude: tuple[str, ...]
    problem: str


@dataclass(frozen=True, slots=True, kw_only=True)
class McpServers:
    servers: tuple[McpServer, ...]
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class McpRef:
    name: str
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AddMcp(McpRef):
    url: str = ""
    command: str = ""
    args: tuple[str, ...] = ()
    headers: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    oauth: bool = False
    enabled: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class EnableMcp(McpRef):
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FilterMcp(McpRef):
    include: tuple[str, ...] | None
    """An empty list exposes no tools. Null restores all tools except exclusions."""
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class McpTool:
    name: str
    description: str
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class McpProbe:
    ok: bool
    seconds: float
    tools: tuple[McpTool, ...]
    error: str
    next_step: str
    resources: bool
    prompts: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class McpLogin:
    url: str
