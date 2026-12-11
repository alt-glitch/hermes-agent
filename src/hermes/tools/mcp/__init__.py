"""MCP: the client for the servers a user configures, and their tools as tools the model can call.

JSON-RPC is spoken here on the standard library (no SDK import, nothing to install, nothing heavy
when `tools[]` is built).

- `config`: `mcp_servers.<name>.*`, `mcp.*` and `HERMES_SAFE_MODE` parsed into `Settings` /
  `ServerConfig`.
- `hub`: `Hub`, one profile's servers: reconcile with config, offer specs to a surface, late tools.
- `_lifecycle`: the connection state machine as data (`State`, `Event`, `TABLE`).
- `_connection`: one server's connection and its supervisor thread.
- `_rpc`, `_transports`: JSON-RPC sessions over stdio, Streamable HTTP and legacy SSE.
- `_schema`: tool names, parameter schemas and the renamed-key table (`Keys`).
- `_calls`, `_render`: one call (trust gate, breaker, recovery) and the text the model reads.
- `_elicit`: elicitation through `ToolContext.ask`, sampling through `ToolContext.sampler`.
- `_oauth`: the token files of `auth: oauth` servers, refresh and authorization.
- `_screen`, `_env`: the security screen of an entry (`screen`), the stdio child's environment.
- `manage`: the MCP actions of `manage_connections`. `commands`: what `hermes mcp ...` does.
"""

from hermes.tools.mcp._screen import problems as screen
from hermes.tools.mcp.config import ServerConfig, Settings
from hermes.tools.mcp.hub import Hub, Offer

__all__ = ["Hub", "Offer", "ServerConfig", "Settings", "screen"]
