"""Plugin HTTP routes (`[[http]]`, API 1.5): one profile's routes as one handler on the gateway's listener.

The gateway hands `PluginRoutes` a request under `/api/plugins/<id>/` only after it checked the caller's
credential and picked this profile (`gateway.process.host`); here the path is matched against the enabled
plugins' rows and the handler runs through the call boundary in a worker thread, so a slow or stuck
handler holds a thread, never the gateway's loop. Answers are FastAPI's shapes, which `main`'s dashboard
routes gave and the mobile apps read: `{"detail": ...}` with 404 (no such plugin or path), 405 (the path
with another method), the handler's `HttpError` status, or 500 when the handler failed.
"""

import asyncio
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.gateway.listener.server import Request, Response

if TYPE_CHECKING:
    from hermes_plugin import Http

    from hermes.plugins.runtime.host import Plugins

log = logging.getLogger("hermes.plugins")

PREFIX = "/api/plugins/"


def _detail(status: int, detail: Any) -> Response:
    return Response.json(status, {"detail": detail})


def _match(template: str, path: str) -> dict[str, str] | None:
    """The `{name}` values when *path* fits *template* (a trailing slash is ignored), else None."""
    want, got = template.rstrip("/").split("/"), path.rstrip("/").split("/")
    if len(want) != len(got):
        return None
    params: dict[str, str] = {}
    for pattern, part in zip(want, got, strict=True):
        if pattern.startswith("{") and pattern.endswith("}"):
            if not part:
                return None
            params[pattern[1:-1]] = part
        elif pattern != part:
            return None
    return params


class PluginRoutes:
    """The `[[http]]` rows of one profile's enabled plugins, by plugin id."""

    def __init__(self, plugins: Plugins) -> None:
        self.plugins = plugins
        self.rows: dict[str, list[Http]] = {}
        for entry, row in plugins.each_enabled(lambda m: m.http):
            self.rows.setdefault(entry.id, []).append(row)

    def __bool__(self) -> bool:
        return bool(self.rows)

    async def __call__(self, request: Request) -> Response:
        plugin_id, _, rest = request.path.removeprefix(PREFIX).partition("/")
        rows = self.rows.get(plugin_id, [])
        found = [(row, params) for row in rows if (params := _match(row.path, "/" + rest)) is not None]
        if not found:
            return _detail(404, "Not Found")
        chosen = next(((row, params) for row, params in found if row.method == request.method), None)
        if chosen is None:
            return _detail(405, "Method Not Allowed")
        row, params = chosen
        return await asyncio.to_thread(self._run, plugin_id, row, params, request, "/" + rest)

    def _run(self, plugin_id: str, row: Http, params: Mapping[str, str], request: Request, path: str) -> Response:
        from hermes_plugin.http import HttpError, HttpRequest, HttpResponse

        from hermes.plugins.runtime.call import Failed

        given = HttpRequest(method=request.method, path=path, params=dict(params), query=dict(request.query),
                            headers=dict(request.headers), body=request.body,
                            plugin=self.plugins.activation(plugin_id).handle)
        result = self.plugins.call(plugin_id, row.handler, given, deadline=self.plugins.hook_timeout)
        if isinstance(result, Failed):
            if isinstance(result.error, HttpError):
                return _detail(result.error.status, result.error.detail)
            log.error("plugin %s failed in %s %s: %s", plugin_id, row.method, row.path, result.reason)
            return _detail(500, "Internal Server Error")
        if isinstance(result, HttpResponse):
            body, headers = result.encoded()
            return Response(result.status, body, headers)
        try:
            return Response.json(200, result)
        except (TypeError, ValueError) as error:
            log.error("plugin %s answered %s %s with a value that is not JSON: %s", plugin_id, row.method,
                      row.path, error)
            return _detail(500, "Internal Server Error")


__all__ = ["PREFIX", "PluginRoutes"]
