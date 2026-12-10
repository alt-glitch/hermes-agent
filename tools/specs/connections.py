"""Tool specs: manage_connections, manage_catalog. Schemas: ``connections.json``."""

from tools.spec import ToolSpec


def handle_manage_connections(args, **kw):
    from tools.connectors.gateway import config as gateway_config
    from tools.connectors.tool import manage_connections

    return manage_connections(
        args,
        session_id=kw.get("session_id"),
        tool_call_id=kw.get("tool_call_id"),
        connectors_available=gateway_config.connectors_available,
    )


def handle_manage_catalog(args, **kw):
    from tools.connectors.catalog_tool import manage_catalog

    return manage_catalog(args, session_id=kw.get("session_id"))


def specs(s):
    return (
        ToolSpec(
            name="manage_connections",
            toolset="connections",
            schema=s["manage_connections"],
            handler="tools.specs.connections:handle_manage_connections",
            emoji="🔗",
        ),
        ToolSpec(
            name="manage_catalog",
            toolset="catalog",
            schema=s["manage_catalog"],
            handler="tools.specs.connections:handle_manage_catalog",
            emoji="🧩",
        ),
    )
