"""One connect attempt and how MCP fails, in this package's words: no SDK here.

`Plan` is what an attempt opens and who hears from the server; `Discovered` what a live session learned.
`Closed(in_flight=...)` (the transport ended; whether the request had left), `Refused(status)` (an HTTP status
the SDK folds into a JSON-RPC error: 401/403 are credentials, 404 a forgotten session), `RpcError` (the server
answered with an error), `MissingCommand`: what `calls` needs to decide a retry.

`sdk()` is the package's one lazy seam: the SDK side (`client.session`, `client.oauth`, `client.signin`, the
`mcp` SDK under them, about half a second to import) loads when a server first connects or signs in, never
with the package (`test_tools_import_cost`).
"""

import errno
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.json import JsonMapping
from hermes.tools.mcp.client.tokens import Tokens
from hermes.tools.mcp.config import ServerConfig

if TYPE_CHECKING:
    import httpx2

    from hermes.tools.mcp.client.session import Live
    from hermes.tools.mcp.client.signin import Started

MAX_PAGES = 50
MIN_READ_TIMEOUT = 300.0
STDERR_CAP = 2 * 1024 * 1024
_FALLBACK_TO_SSE = frozenset({400, 405, 406, 411})


class Closed(Exception):
    """The transport ended. `in_flight`: the request had been sent, so it may have run."""

    def __init__(self, detail: str, *, in_flight: bool = False) -> None:
        super().__init__(detail)
        self.in_flight = in_flight


class Refused(Exception):
    """An HTTP status other than success. 401/403: the credentials; 404 on a session: the server
    forgot it (a restart). The request did not run."""

    def __init__(self, status: int, detail: str = "") -> None:
        super().__init__(f"HTTP {status}: {detail}" if detail else f"HTTP {status}")
        self.status = status


class RpcError(Exception):
    """The server answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class MissingCommand(OSError):
    """The stdio command is not on the child's PATH."""


@dataclass(frozen=True, slots=True)
class Discovered:
    """What one successful connect learned."""

    tools: tuple[JsonMapping, ...]
    capabilities: JsonMapping
    instructions: str = ""
    server_info: JsonMapping = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Stdio:
    """A child process: the resolved command and its arguments (empty when a test's opener stands in), where
    it runs, and the file its stderr goes to (None: ours)."""

    argv: tuple[str, ...] = ()
    cwd: str = "/"
    stderr_log: Path | None = None


@dataclass(frozen=True, slots=True)
class Http:
    """A server at a URL: the legacy HTTP+SSE pair instead of Streamable HTTP (*sse*), and its credentials: the
    token files (a hub: refresh only), an httpx2 `Auth`, or none."""

    sse: bool = False
    auth: Tokens | httpx2.Auth | None = None


@dataclass(frozen=True, slots=True)
class Plan:
    """One connect attempt: what to open (*channel*) and who hears from the server."""

    config: ServerConfig
    channel: Stdio | Http = Stdio()
    env: Mapping[str, str] = field(default_factory=dict)   # stdio: the child's; HTTP: the profile's (TLS)
    elicit: Callable[[JsonMapping], JsonMapping] | None = None     # blocking; None: not offered
    sample: Callable[[JsonMapping], JsonMapping] | None = None     # blocking; None: not offered
    changed: Callable[[], None] = lambda: None                                 # tools/list_changed
    ended: Callable[[Live, BaseException], None] = lambda _l, _e: None      # a live session ended


Opener = Callable[[Plan, "Live"], AbstractAsyncContextManager[tuple[Any, Any]]]
"""Opens the transport for one attempt and yields the SDK's stream pair (`open_transport`, or a test's
in-process server)."""


def falls_back_to_sse(exc: BaseException) -> bool:
    """Streamable HTTP refused in a way a legacy SSE server refuses it."""
    return isinstance(exc, Refused) and exc.status in _FALLBACK_TO_SSE


def missing(command: str) -> MissingCommand:
    return MissingCommand(errno.ENOENT, f"missing executable '{command}' (not found on PATH)")


@dataclass(frozen=True, slots=True)
class Sdk:
    """The SDK side of the client, as the rest of the package calls it."""

    connect: Callable[..., Live]           # session.connect(plan, runtime, opener=None, *, wait)
    authorize: Callable[..., Started]      # signin.authorize(home, server, url, options=None, *, wait=600.0)


def sdk() -> Sdk:
    """The SDK side, imported on first use (the lazy seam named in `scripts/lint/slop.toml`)."""
    from hermes.tools.mcp.client import session, signin

    return Sdk(session.connect, signin.authorize)
