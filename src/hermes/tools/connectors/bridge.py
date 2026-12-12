"""Search, describe and call tools that live on the connector gateway.

Resolve a name against a fresh schema before execution. A vendor can publish both
an app-prefixed name and its short form. All three operations prefer the former.
"""

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.core.json import JsonObject, JsonValue, as_object, as_str, to_json
from hermes.tools.connectors import files
from hermes.tools.connectors.gateway import Client, Failure, rows

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

PREFIX = "connectors__"
LIMIT = 10
_NAME = re.compile(r"^connectors__([a-z0-9][a-z0-9_-]{0,63}?)__([a-zA-Z0-9_.:-]{1,256})$")
_POLICY = ("This connector requires model data protections that Hermes cannot guarantee for this session. "
           "The connector data was withheld.")


def restricted(body: JsonObject) -> bool:
    """Withhold constrained provider data until the active model can enforce its policy."""
    policy = body.get("dataUse", body.get("data_use"))
    if policy is None:
        return False
    return not isinstance(policy, dict) or policy.get("requires") != []


@dataclass(frozen=True, slots=True)
class Tool:
    connector: str
    slug: str
    description: str
    parameters: JsonObject
    restricted: bool
    uploads: tuple[files.Location, ...] = ()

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
                result[name] = tool
                break
    return result


@dataclass(frozen=True, slots=True)
class Execute:
    """A normal tool handler, so plugin hooks see the resolved tool and its checked arguments."""

    client: Client
    tool: Tool

    def __call__(self, args: Mapping[str, object], ctx: ToolContext) -> str:
        def refusal(code: str, message: str) -> str:
            return json.dumps({"error": {"code": code, "message": message, "connector": self.tool.connector}})

        if self.tool.restricted:
            return refusal("DATA_USE_UNSUPPORTED", _POLICY)
        ctx.cancel.check()
        try:
            arguments = files.stage(self.client, ctx, self.tool.connector, self.tool.short, to_json(args),
                                    self.tool.uploads)
        except Failure as exc:
            return refusal(exc.code, str(exc))
        call: JsonObject = {"connector": self.tool.connector, "tool": self.tool.short, "arguments": arguments}
        request: JsonObject = {"call": call}
        if self.client.return_to:
            request["returnTo"] = self.client.return_to
        try:
            reply = self.client.request("POST", "/execute", request, key=str(uuid.uuid4()))
        except Failure as exc:
            return refusal(exc.code, str(exc))
        row = as_object(reply.get("result"))
        if row is None or row.get("connector", self.tool.connector) != self.tool.connector or (
                row.get("tool", self.tool.short) not in (self.tool.slug, self.tool.short)):
            return refusal("INVALID_RESPONSE", "The connector returned a different tool's result.")
        if restricted(reply) or restricted(row):
            return refusal("DATA_USE_UNSUPPORTED", _POLICY)
        if row.get("error") is not None:
            return refusal("PROVIDER_ERROR", "The connector could not complete this request.")
        out: JsonObject = {"response": files.save(ctx, row.get("data"))}
        if isinstance(row.get("account"), str):
            out["account"] = row["account"]
        return json.dumps(out, ensure_ascii=False)


def envelope(results: list[JsonObject]) -> str:
    failed = sum("error" in row for row in results)
    data: list[JsonValue] = list(results)
    return json.dumps({"results": data, "success_count": len(results) - failed, "error_count": failed,
                       "total_count": len(results)}, ensure_ascii=False)
