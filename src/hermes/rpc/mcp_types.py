"""The profile's MCP servers. Listing one never opens a connection or returns its secrets."""

from dataclasses import dataclass, field
from typing import Literal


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
class ProbeMcp(McpRef):
    refresh: bool = False
    """Connect even when an open conversation already holds the server live (main's `refresh`): by default its
    tools are read from that connection, so a test never opens a second one (single-session servers evict the
    first, main #89576)."""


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
    """Open `url` in a browser; poll `session` (`mcp.login.poll`) for the outcome."""

    url: str
    session: str


@dataclass(frozen=True, slots=True, kw_only=True)
class McpSignInRef:
    name: str
    session: str


@dataclass(frozen=True, slots=True, kw_only=True)
class StartMcpSignIn(McpRef):
    client_redirect_uri: str = ""
    """A loopback http redirect on the client's machine (`http://127.0.0.1:<port>/callback`), for a backend the
    browser cannot reach: no listener is opened here and the client relays the redirect through
    `mcp.login.callback` (main's client_redirect_uri). Empty: this backend listens itself."""


@dataclass(frozen=True, slots=True, kw_only=True)
class McpSignInCallback(McpSignInRef):
    """The browser's redirect query as the client caught it."""

    code: str = ""
    state: str = ""
    error: str = ""
    iss: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class McpSignIn:
    """A browser sign-in's outcome (`main`'s oauth.poll): `pending` until the browser comes back; `error` says why
    it failed, was cancelled, or that the session is unknown or expired."""

    status: Literal["pending", "approved", "error"]
    error: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SetMcpKey(McpRef):
    """An API key or bearer token for a configured server. It goes to the profile's `.env` (under `env_var`,
    default `MCP_<NAME>_API_KEY`); config.yaml keeps only a `${...}` reference: the `Authorization: Bearer`
    header of an HTTP server, an `env` entry of a local one."""

    value: str = field(repr=False)
    env_var: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class McpKeySaved:
    env_var: str
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class McpServerStatus:
    """One server as this profile's running conversations last saw it (`main`'s `mcp.servers.status` row).

    `status`: connected, connecting, failed, lazy (registered, not started until a tool needs it), disabled,
    or configured (no running conversation has it). `needs_auth`: parked until someone signs in. `source`:
    config (config.yaml) or plugin (declared by an enabled plugin). `local`: it runs beside the agent (a command,
    or a loopback URL), so a failure is usually an app that is not open, not an outage."""

    name: str
    transport: str
    tools: int
    connected: bool
    disabled: bool
    status: str
    needs_auth: bool
    source: str
    local: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class McpStatus:
    servers: tuple[McpServerStatus, ...]
    checked_at: int
    """Epoch milliseconds of this read."""
