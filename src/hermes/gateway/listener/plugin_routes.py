"""The gate in front of plugins' HTTP routes (`[[http]]`) on the gateway's listener.

`main` served a plugin's REST routes from its dashboard at `/api/plugins/<id>/...`, and the mobile apps call
them there. Here the same paths are on the gateway's one listener: `?profile=<name>` picks whose plugin
answers (the launch profile when none is named), as `main`'s dashboard bound a request to the profile its
`?profile=` named; `/p/<profile>/api/plugins/...` reaches the same place. Before any plugin code runs the
caller must present a session token the way `main`'s dashboard took it (`web_server._has_valid_session_token`):
`X-Hermes-Session-Token: <token>` or `Authorization: Bearer <token>`. The tokens are the listener's
`API_SERVER_KEY` and `HERMES_DASHBOARD_SESSION_TOKEN` (main's deployment session token; `file:<path>` names a
file holding it) when the gateway's environment sets it. Every refusal is FastAPI's `{"detail": ...}`, the
shape the apps read: 401 no valid token (`main`'s "Unauthorized"), then 400 a malformed profile name, 404 a
profile not served here, 404 no such plugin route.
"""

import dataclasses
import hmac
import logging
from collections.abc import Iterable, Mapping
from pathlib import Path

from hermes.core.home import PROFILE_ID_RE
from hermes.gateway.listener.server import Handler, Request, Response, Stream

log = logging.getLogger("hermes.gateway")

PREFIX = "/api/plugins/"
SESSION_HEADER = "x-hermes-session-token"


def _detail(status: int, detail: str) -> Response:
    return Response.json(status, {"detail": detail})


def session_token(environ: Mapping[str, str]) -> str:
    """`HERMES_DASHBOARD_SESSION_TOKEN`, read from its file when it says `file:<path>` (empty: none). An
    unreadable file is logged and accepts nothing (`main` refused to start the dashboard)."""
    given = environ.get("HERMES_DASHBOARD_SESSION_TOKEN", "")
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


async def answer(request: Request, path: str, prefixed: str | None, launch: str, tokens: Iterable[str],
                 served: Mapping[str, Handler | None]) -> Response | Stream:
    """The answer to a request for *path* (under `PREFIX`). *prefixed* is the profile a `/p/<profile>/` path
    named; *served* maps each profile served here to its plugins' routes (None: it has none). The token is
    checked first, as `main`'s auth middleware ran before any route: a caller without one learns nothing
    about which profiles exist."""
    if not authorized(request, tokens):
        return _detail(401, "Unauthorized")
    profile = prefixed or request.query.get("profile") or launch
    if profile != "default" and not PROFILE_ID_RE.fullmatch(profile):
        return _detail(400, f"Invalid profile name '{profile}'.")
    if profile not in served:
        return _detail(404, f"Profile '{profile}' does not exist.")
    routes = served[profile]
    if routes is None:
        return _detail(404, "Not Found")
    return await routes(dataclasses.replace(request, path=path))
