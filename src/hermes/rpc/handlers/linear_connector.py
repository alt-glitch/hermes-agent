"""Read-only fallback for a Linear URL owned by a profile with a connected account."""

import json

from hermes.core.config.store import Unreadable
from hermes.core.home import Home
from hermes.core.json import JsonObject, as_object
from hermes.rpc.handlers import config_files, link_content
from hermes.rpc.links import LinkPreview, LinkRef
from hermes.rpc.server import Fail
from hermes.tools import ConversationState, ToolContext
from hermes.tools.connectors import bridge, gateway

_NAME = "connectors__linear__RUN_QUERY_OR_MUTATION"


def _unwrap(payload: object) -> object:
    # The gateway's provider can wrap a GraphQL response as a JSON string or
    # as a second data envelope. An error at any depth invalidates the body.
    for _ in range(4):
        if isinstance(payload, str):
            payload = json.loads(payload)
        if not isinstance(payload, dict):
            break
        if payload.get("errors"):
            return payload
        if payload.get("error") or payload.get("successful") is False:
            break
        if "issue" in payload or "organization" in payload:
            return {"data": payload}
        payload = payload.get("data")
    raise Fail("busy", "The Linear connector returned no issue.")


def fetch(home: Home, env: dict[str, str], ref: LinkRef, query: str) -> LinkPreview | None:
    """Do not start sign-in, create an account, or grant a tool to the model."""
    try:
        config = config_files.store(home).load(lookup=env.get)
    except Unreadable:
        return None
    ctx = ToolContext(home, home.path, env, config, "", "desktop", ConversationState())
    if not gateway.available(ctx):
        return None
    try:
        client = gateway.Client.open(ctx)
        tool = bridge.describe(client, [_NAME]).get(_NAME)
        if not tool or tool.restricted:
            return None
        arguments: JsonObject = {"query_or_mutation": query, "variables": {"id": ref.identifier}}
        for slug in dict.fromkeys((tool.slug, tool.short)):
            reply = client.execute("linear", slug, arguments)
            row = as_object(reply.get("result"))
            if (not row or bridge.restricted(reply) or bridge.restricted(row)
                    or row.get("connector", "linear") != "linear"
                    or row.get("tool", slug) not in (tool.slug, tool.short)):
                return None
            if row.get("error") is not None:
                detail = as_object(row.get("error")) or {}
                if bridge.restricted(detail):
                    return None
                code = detail.get("code")
                if code == "TOOL_NOT_FOUND":
                    continue
                if code == "PROVIDER_RATE_LIMITED":
                    raise Fail("busy", "Linear rate limit reached.", limited=True)
                if code in ("CONNECTION_REQUIRED", "CONNECTION_EXPIRED", "TOOL_NOT_ALLOWED",
                            "ALIAS_REQUIRED", "ALIAS_UNKNOWN"):
                    return None
                raise Fail("busy", "The Linear connector is unavailable.")
            return link_content.linear(ref, _unwrap(row.get("data")))
    except gateway.Failure as error:
        if error.code == "NO_TOKEN" or error.status in (401, 403, 404):
            return None
        raise Fail("busy", "The Linear connector is unavailable.", limited=error.status == 429,
                   retry_after=error.retry_after) from error
    return None
