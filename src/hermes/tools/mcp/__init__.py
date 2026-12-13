"""MCP: the client for the servers a user configures, and their tools as tools the model can call.

MCP is spoken through the `mcp` SDK, as `main` does; it is imported when the first server connects,
never when `tools[]` is built from the schema cache or when the package is imported.

- `config`: `mcp_servers.<name>.*`, `mcp.*` and `HERMES_SAFE_MODE` parsed into `Settings` /
  `ServerConfig`.
- `hub`: `Hub`, one profile's servers: reconcile with config, offer specs to a surface, late tools.
- `client.lifecycle`: the connection state machine as data (`State`, `Event`, `TABLE`).
- `client.connection`: one server's connection and its supervisor thread.
- `client.attempt`: one connect attempt (`Plan`) and failures in this package's words (`Closed`, `Refused`,
  `RpcError`); `sdk()`, the one lazy seam to the SDK side.
- `client.session`: the SDK: one session over stdio, Streamable HTTP or legacy SSE. `client.runtime`: the
  event loop it runs on.
- `schema`: tool names, parameter schemas and the renamed-key table (`Keys`).
- `calls`, `render`: one call (trust gate, breaker, recovery) and the text the model reads.
- `client.elicitation`: elicitation through `ToolContext.ask`, sampling through `ToolContext.sampler`.
- `client.tokens`: the token files of `auth: oauth` servers; `client.oauth`: the SDK's OAuth over them (refresh);
  `client.signin`: the browser sign-in.
- `screening`, `client.environment`: the security screen of an entry (`screen`), the stdio child's environment.
- `manage`: the MCP actions of `manage_connections`. `commands`: what `hermes mcp ...` does.
"""

from hermes.tools.mcp.config import ServerConfig, Settings
from hermes.tools.mcp.screening import problems as screen

# `Hub`, `Offer`, `shared`, `close_shared` are `hermes.tools.mcp.hub`'s: importing the package (a toolset
# reading `mcp_servers`, a config upgrade screening an entry) must not load the client.
__all__ = ["ServerConfig", "Settings", "screen"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["commands", "config", "hub", "manage"]
