"""Plugin session environment (`[[env]]`) and MCP servers (`[[mcp]]`): what the host hands the tool layer.

`session_env(plugins, session_id)` is asked each time a command the agent runs is started; each handler
runs under a short deadline and may set only the names it declared (None unsets one). The tool layer's
child environment applies it (tools lead: `ToolContext.session_env`, see the plan's asks).
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins

ENV_DEADLINE = 2.0


def session_env(plugins: Plugins, session_id: str) -> dict[str, str | None]:
    from hermes.plugins.runtime.call import Failed

    out: dict[str, str | None] = {}
    for entry, env in plugins.each_enabled(lambda m: m.env):
        answer = plugins.call(entry.id, env.handler, session_id, plugins.activation(entry.id).handle,
                              deadline=ENV_DEADLINE)
        if isinstance(answer, Failed) or not isinstance(answer, Mapping):
            continue
        for name in env.names:
            if name in answer and (answer[name] is None or isinstance(answer[name], str)):
                out[name] = answer[name]
    return out


def mcp_servers(plugins: Plugins) -> dict[str, dict[str, object]]:
    """Resolve enabled manifests to server entries without importing plugin code."""
    servers: dict[str, dict[str, object]] = {}
    for entry, server in plugins.each_enabled(lambda manifest: manifest.mcp):
        config: dict[str, object] = {"env": {key: "${" + key + "}" for key in server.env}}
        if server.url:
            config["url"] = server.url
        else:
            config.update(command=server.command, args=list(server.args), cwd=str(entry.path))
        servers.setdefault(server.name, config)
    return servers
