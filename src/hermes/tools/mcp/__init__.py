"""MCP: the client for the servers a user configures, and their tools as tools the model can call.

JSON-RPC is spoken here on the standard library (no SDK import, nothing to install, nothing heavy
when `tools[]` is built).

- `config`: `mcp_servers.<name>.*`, `mcp.*` and `HERMES_SAFE_MODE` parsed into `Settings` /
  `ServerConfig`.
- `hub`: `Hub`, one profile's servers: reconcile with config, offer specs to a surface, late tools.
- `Owner`: the profile directory which authorized a CLI operation or live connection, rechecked after waits.
- `client.lifecycle`: the connection state machine as data (`State`, `Event`, `TABLE`).
- `client.connection`: one server's connection and its supervisor thread.
- `client.jsonrpc`, `client.transports`: JSON-RPC sessions over stdio, Streamable HTTP and legacy SSE.
- `schema`: tool names, parameter schemas and the renamed-key table (`Keys`).
- `calls`, `render`: one call (trust gate, breaker, recovery) and the text the model reads.
- `client.elicitation`: elicitation through `ToolContext.ask`, sampling through `ToolContext.sampler`.
- `client.oauth`: the token files of `auth: oauth` servers, refresh and authorization.
- `screening`, `client.environment`: the security screen of an entry (`screen`), the stdio child's environment.
- `manage`: the MCP actions of `manage_connections`. `commands`: what `hermes mcp ...` does.
"""

from hermes.tools.mcp.config import ServerConfig, Settings
from hermes.tools.mcp.hub import Hub, Offer
from hermes.tools.mcp.owner import Owner
from hermes.tools.mcp.screening import problems as screen

__all__ = ["Hub", "Offer", "Owner", "ServerConfig", "Settings", "screen"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["commands", "config", "hub", "manage"]
