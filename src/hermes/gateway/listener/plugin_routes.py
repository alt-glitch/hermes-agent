"""The gate in front of plugins' HTTP routes (`[[http]]`) on the gateway's listener.

`main` served a plugin's REST routes from its dashboard at `/api/plugins/<id>/...`, and the mobile apps call
them there. Here the same paths are on the gateway's one listener: `?profile=<name>` picks whose plugin
answers (the launch profile when none is named), as `main`'s dashboard bound a request to the profile its
`?profile=` named; `/p/<profile>/api/plugins/...` reaches the same place. Before any plugin code runs the
caller must present a session token the way `main`'s dashboard took it (`web_server._has_valid_session_token`):
`X-Hermes-Session-Token: <token>` or `Authorization: Bearer <token>`. The tokens are the listener's
`API_SERVER_KEY`, `HERMES_DASHBOARD_SESSION_TOKEN` (main's deployment session token; `file:<path>` names a
file holding it) when the gateway's environment sets it, and the named profile's own `API_SERVER_KEY` for its
own routes. Every refusal is FastAPI's `{"detail": ...}`, the shape the apps read: 401 no valid token
(`main`'s "Unauthorized"; a profile not served here has no key of its own, so a caller without a shared token
learns nothing about which profiles exist), then 400 a malformed profile name, 404 a profile not served here.
"""

import asyncio
import dataclasses
import hmac
import logging
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes_plugin.http import HttpError, HttpRequest, HttpResponse

from hermes.core.home import PROFILE_ID_RE
from hermes.gateway.listener.server import Request, Response
from hermes.plugins import Failed

if TYPE_CHECKING:
    from hermes_plugin import Http

    from hermes.plugins import Plugins

log = logging.getLogger("hermes.gateway")

PREFIX = "/api/plugins/"
SESSION_HEADER = "x-hermes-session-token"


@dataclasses.dataclass(frozen=True, slots=True)
class Target:
    """A profile served here, as its plugin routes see it: its own `API_SERVER_KEY` ("" without one) and
    its plugins (None: it has none)."""

    key: str
    plugins: Plugins | None


def _detail(status: int, detail: object) -> Response:
    return Response.json(status, {"detail": detail})


def session_token(environ: Mapping[str, str]) -> str:
    """`HERMES_DASHBOARD_SESSION_TOKEN`, read from its file when it says `file:<path>` (empty: none). An
    unreadable file is logged and accepts nothing (`main` refused to start the dashboard)."""
    given = environ.get("HERMES_DASHBOARD_SESSION_TOKEN", "").strip()
    if not given.startswith("file:"):
        return given
    try:
        return Path(given.removeprefix("file:")).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError) as error:
        log.error("HERMES_DASHBOARD_SESSION_TOKEN names an unreadable token file: %s", error)
        return ""


def authorized(request: Request, tokens: Iterable[str]) -> bool:
    """Whether the request carries one of *tokens* in `X-Hermes-Session-Token` or as a Bearer."""
    header = request.headers.get(SESSION_HEADER, "").encode()
    bearer = request.headers.get("authorization", "").encode()
    found = False
    for token in tokens:
        if token:
            found |= bool(header) and hmac.compare_digest(header, token.encode())
            found |= hmac.compare_digest(bearer, f"Bearer {token}".encode())
    return found


async def answer(request: Request, path: str, prefixed: str | None, launch: str, shared: Iterable[str],
                 target: Callable[[str], Target | None]) -> Response:
    """The answer to a request for *path* (under `PREFIX`). *prefixed* is the profile a `/p/<profile>/` path
    named; *shared* the tokens good for every profile; *target* the served profile of a name (None: not
    served here). The token is checked first, as `main`'s auth middleware ran before any route."""
    profile = prefixed or request.query.get("profile") or launch
    valid = profile == "default" or PROFILE_ID_RE.fullmatch(profile) is not None
    found = target(profile) if valid else None
    if not authorized(request, (*shared, found.key if found is not None else "")):
        return _detail(401, "Unauthorized")
    if not valid:
        return _detail(400, f"Invalid profile name '{profile}'.")
    if found is None:
        return _detail(404, f"Profile '{profile}' does not exist.")
    return await routed(found.plugins, request, path.removeprefix(PREFIX))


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


async def routed(plugins: Plugins | None, request: Request, rest: str) -> Response:
    """The answer of the enabled plugin `<id>` in *rest* (`<id>/<path>`): 404 "Plugin not found" when no
    enabled plugin has that id (`main`'s runtime gate), 404 "Not Found" when it has no row for the path, 405
    when its rows for the path take another method; else its handler's answer, run through the plugin call
    boundary in a worker thread, so a handler that waits (the connector's `/pair` waits up to 15 s) holds a
    thread, never the gateway's loop."""
    plugin_id, _, tail = rest.partition("/")
    entry = plugins.entry(plugin_id) if plugins is not None else None
    if plugins is None or entry is None or entry not in plugins.enabled or entry.manifest is None:
        return _detail(404, "Plugin not found")
    found = [(row, params) for row in entry.manifest.http if (params := _match(row.path, "/" + tail)) is not None]
    if not found:
        return _detail(404, "Not Found")
    chosen = next(((row, params) for row, params in found if row.method == request.method), None)
    if chosen is None:
        return _detail(405, "Method Not Allowed")
    row, params = chosen
    given = HttpRequest(method=request.method, path="/" + tail, params=params, query=dict(request.query),
                        headers=dict(request.headers), body=request.body,
                        plugin=plugins.activation(plugin_id).handle)
    return await asyncio.to_thread(_run, plugins, plugin_id, row, given)


def _run(plugins: Plugins, plugin_id: str, row: Http, given: HttpRequest) -> Response:
    result = plugins.call(plugin_id, row.handler, given, deadline=plugins.hook_timeout)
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
        log.error("plugin %s answered %s %s with a value that is not JSON: %s", plugin_id, row.method, row.path,
                  error)
        return _detail(500, "Internal Server Error")
