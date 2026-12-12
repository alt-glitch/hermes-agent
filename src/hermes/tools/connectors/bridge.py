"""Search, describe and call tools that live on the connector gateway.

Resolve a name against a fresh schema before execution. A vendor can publish both
an app-prefixed name and its short form. All three operations prefer the former.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from hermes.core.json import JsonObject, JsonValue, as_object, as_str, to_json
from hermes.tools.connectors import files
from hermes.tools.connectors.gateway import DATA_USE_MESSAGE, Client, Failure, family, link, rows
from hermes.tools.connectors.gateway import restricted as restricted

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

PREFIX = "connectors__"
LIMIT = 10
_NAME = re.compile(r"^connectors__([a-z0-9][a-z0-9_-]{0,63}?)__([a-zA-Z0-9_.:-]{1,256})$")

@dataclass(frozen=True, slots=True)
class Tool:
    connector: str
    slug: str
    description: str
    parameters: JsonObject
    restricted: bool
    uploads: tuple[files.Location, ...] = ()
    literal: str | None = None

    @property
    def short(self) -> str:
        return self.slug.removeprefix(self.connector.upper() + "_")

    @property
    def name(self) -> str:
        return f"{PREFIX}{self.connector}__{self.short}"

    @property
    def function(self) -> JsonObject:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


def _local_schema(schema: JsonValue) -> bool:
    """The validator must never resolve a remote document on the connector's behalf."""
    if isinstance(schema, list):
        return all(_local_schema(item) for item in schema)
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in ("$ref", "$dynamicRef", "$recursiveRef") and not (
                    isinstance(value, str) and value.startswith("#")):
                return False
            if not _local_schema(value):
                return False
    return True


def _schemas(document: JsonObject) -> dict[str, Tool]:
    result: dict[str, Tool] = {}
    schemas = as_object(document.get("schemas"))
    if schemas is None:
        raise Failure("The connector gateway did not return tool schemas.")
    for slug, fields in schemas.items():
        if not isinstance(fields, dict):
            continue
        connector = (as_str(fields.get("connector")) or "").lower()
        if not connector or fields.get("tool", slug) != slug:
            continue
        params = as_object(fields.get("inputSchema", {"type": "object", "properties": {}}))
        if params is None or not _local_schema(params):
            continue
        shown, uploads = files.parameters(params)
        tool = Tool(connector, slug, as_str(fields.get("description")) or "", shown,
                    restricted(document) or restricted(fields), uploads)
        if _NAME.fullmatch(tool.name):
            result[slug] = tool
    return result


def search(client: Client, queries: Sequence[str]) -> list[list[Tool]]:
    payload = client.request("POST", "/search", {"queries": [{"useCase": q} for q in queries]})
    schemas = _schemas(payload)
    groups = rows(payload, "results")
    combined: list[list[Tool]] = []
    for index, query in enumerate(queries):
        group = groups[index] if index < len(groups) else {}
        names = group.get("tools")
        picked: dict[str, Tool] = {}
        if isinstance(names, list) and group.get("useCase", query) == query:
            for name in names:
                if (isinstance(name, str) and (tool := schemas.get(name)) is not None
                        and (tool.name not in picked or tool.short != tool.slug)):
                    picked[tool.name] = tool
        combined.append(list(picked.values()))
    return combined


def describe(client: Client, names: Sequence[str]) -> dict[str, Tool]:
    wanted: dict[str, tuple[str, str]] = {}
    for name in names:
        if match := _NAME.fullmatch(name):
            app, slug = match.groups()
            wanted[name] = f"{app.upper()}_{slug}", slug
    if not wanted:
        return {}
    unique = dict.fromkeys(slug for pair in wanted.values() for slug in pair)
    schemas = _schemas(client.request("POST", "/schemas", {"tools": list(unique)}))
    result: dict[str, Tool] = {}
    for name, candidates in wanted.items():
        for slug in candidates:
            if (tool := schemas.get(slug)) is not None and tool.name == name:
                # A fallback still has to describe the same callable under the same protections.
                other = schemas.get(candidates[1])
                if (slug == candidates[0] and other is not None and other.name == name and not other.restricted
                        and other.parameters == tool.parameters and other.uploads == tool.uploads):
                    tool = replace(tool, literal=other.slug)
                result[name] = tool
                break
    return result


def _error(app: str, row: JsonObject, *, delegated: bool = False) -> JsonObject:
    """Forward only known error fields. A provider may return account choices or a sign-in URL."""
    code = as_str(row.get("code")) or "PROVIDER_ERROR"
    message = as_str(row.get("message")) or "The connector could not complete this request."
    error: JsonObject = {"connector": app, "code": code, "message": message}
    if kind := family(code, row.get("family")):
        error["family"] = kind
    if hint := as_str(row.get("hint")):
        error["hint"] = hint
    if code in {"CONNECTION_REQUIRED", "CONNECTION_EXPIRED"}:
        action = "reconnect" if code == "CONNECTION_EXPIRED" else "connect"
        if delegated:
            error.update(message=f"The {app} account needs authorization.",
                         hint="Only the main agent can ask the user to authorize this app.")
        else:
            if address := link(row.get("connectUrl")):
                error["connect_url"] = address
                error.setdefault("hint", f"Show this link to the user to {action} their {app} account.")
            else:
                error.setdefault("hint", f"Use manage_connections to {action} the {app} account.")
            if key := as_str(row.get("connectionId")):
                error["connection_id"] = key
    if code in {"ALIAS_REQUIRED", "ALIAS_UNKNOWN"}:
        details = as_object(row.get("details"))
        if details and details.get("kind") == "account_choice":
            choices = details.get("accounts")
            if isinstance(choices, list) and choices and all(isinstance(a, str) and a for a in choices):
                error["details"] = {"kind": "account_choice", "accounts": choices}
    return error


@dataclass(frozen=True, slots=True)
class Execute:
    """A normal tool handler, so plugin hooks see the resolved tool and its checked arguments."""

    client: Client
    tool: Tool

    def __call__(self, args: Mapping[str, object], ctx: ToolContext) -> str:
        try:
            result = self._run(self.tool.slug, args, ctx)
        except Failure as exc:
            result = {"error": _error(self.tool.connector, {"code": exc.code, "message": str(exc)})}
        return json.dumps(result, ensure_ascii=False)

    def _run(self, slug: str, args: Mapping[str, object], ctx: ToolContext) -> JsonObject:
        if self.tool.restricted:
            raise Failure(DATA_USE_MESSAGE, code="DATA_USE_UNSUPPORTED")
        ctx.cancel.check()
        app = self.tool.connector
        arguments = as_object(files.stage(self.client, ctx, app, slug, to_json(args), self.tool.uploads))
        if arguments is None:
            raise Failure("Connector arguments must be an object.", code="INVALID_ARGUMENTS")
        reply = self.client.execute(app, slug, arguments)
        row = as_object(reply.get("result"))
        if row is None or row.get("connector", app) != app or row.get("tool", slug) not in (slug, self.tool.short):
            raise Failure("The connector returned a different tool's result.", code="INVALID_RESPONSE")
        error = as_object(row.get("error"))
        if restricted(reply) or restricted(row) or (error is not None and restricted(error)):
            raise Failure(DATA_USE_MESSAGE, code="DATA_USE_UNSUPPORTED")
        out: JsonObject = {}
        if row.get("error") is not None:
            if error is None or error.get("connector", app) not in (None, app):
                raise Failure("The connector returned an invalid error.", code="INVALID_RESPONSE")
            if error.get("code") == "TOOL_NOT_FOUND" and self.tool.literal and slug != self.tool.literal:
                return self._run(self.tool.literal, args, ctx)
            out["error"] = _error(app, error, delegated=ctx.delegated)
        else:
            out["response"] = files.save(ctx, row.get("data"))
        if isinstance(row.get("account"), str):
            out["account"] = row["account"]
        return out


def envelope(results: list[JsonObject]) -> str:
    failed = sum("error" in row for row in results)
    data: list[JsonValue] = list(results)
    return json.dumps({"results": data, "success_count": len(results) - failed, "error_count": failed,
                       "total_count": len(results)}, ensure_ascii=False)
