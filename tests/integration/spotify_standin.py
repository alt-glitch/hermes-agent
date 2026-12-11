"""A local stand-in for Spotify: the accounts service (`/authorize`, `/api/token`) and the Web API endpoints
the Spotify plugin's tools call (`/v1/...`), on one port.

- `GET /authorize` remembers the PKCE challenge and redirects to the `redirect_uri` with a one-time `code`
  and the caller's `state`, as Spotify does once the user approves.
- `POST /api/token` exchanges a code (checking client id, redirect URI and the PKCE verifier) or a refresh
  token for an access token. A refresh answers no new refresh token, as Spotify often does.
- `/v1/...` needs `Authorization: Bearer <a live access token>`, else 401 with Spotify's error body.
  `revoke(token)` makes a token answer 401 from then on (an expired token, as far as a client can tell).

Every request is recorded in `requests` (method, path, query, form or JSON body, bearer).
"""
from __future__ import annotations

import base64
import hashlib
import itertools
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

TRACKS = {
    "bb01": {"id": "bb01", "uri": "spotify:track:bb01", "name": "Blackbird", "artists": [{"name": "The Beatles"}],
             "duration_ms": 138000, "album": {"uri": "spotify:album:white", "name": "The Beatles"}},
    "hj02": {"id": "hj02", "uri": "spotify:track:hj02", "name": "Hey Jude", "artists": [{"name": "The Beatles"}],
             "duration_ms": 431000, "album": {"uri": "spotify:album:heyjude", "name": "Hey Jude"}},
}
DEVICES = [{"id": "dev-kitchen", "name": "Kitchen Sonos", "type": "Speaker", "is_active": True, "volume_percent": 40},
           {"id": "dev-phone", "name": "Phone", "type": "Smartphone", "is_active": False, "volume_percent": 80}]


class SpotifyStandIn:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.codes: dict[str, dict[str, str]] = {}
        self.access: set[str] = set()
        self.refresh: dict[str, str] = {}  # refresh token -> client id
        self.counter = itertools.count(1)
        self.playing: dict[str, Any] | None = {"item": TRACKS["bb01"], "progress_ms": 42000, "is_playing": True}
        self.queue: list[dict[str, Any]] = [TRACKS["hj02"]]
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def api(self) -> str:
        return f"{self.url}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def revoke(self, token: str) -> None:
        with self.lock:
            self.access.discard(token)

    def seen(self, method: str, path: str) -> list[dict[str, Any]]:
        with self.lock:
            return [r for r in self.requests if r["method"] == method and r["path"] == path]

    def _issue(self, client_id: str, scope: str, *, with_refresh: bool) -> dict[str, Any]:
        n = next(self.counter)
        payload: dict[str, Any] = {"access_token": f"at-{n}", "token_type": "Bearer", "expires_in": 3600,
                                   "scope": scope}
        self.access.add(f"at-{n}")
        if with_refresh:
            payload["refresh_token"] = f"rt-{n}"
            self.refresh[f"rt-{n}"] = client_id
        return payload

    # -- the endpoints ------------------------------------------------------------------------------------

    def authorize(self, query: dict[str, str]) -> tuple[int, dict[str, str], Any]:
        code = f"code-{next(self.counter)}"
        self.codes[code] = {k: query.get(k, "") for k in ("client_id", "redirect_uri", "code_challenge", "scope")}
        location = f"{query['redirect_uri']}?{urlencode({'code': code, 'state': query.get('state', '')})}"
        return 302, {"Location": location}, None

    def token(self, form: dict[str, str]) -> tuple[int, dict[str, str], Any]:
        if form.get("grant_type") == "authorization_code":
            grant = self.codes.pop(form.get("code", ""), None)
            verifier = form.get("code_verifier", "")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            if (grant is None or grant["client_id"] != form.get("client_id")
                    or grant["redirect_uri"] != form.get("redirect_uri") or grant["code_challenge"] != challenge):
                return 400, {}, {"error": "invalid_grant", "error_description": "Invalid authorization code"}
            return 200, {}, self._issue(grant["client_id"], grant["scope"], with_refresh=True)
        if form.get("grant_type") == "refresh_token":
            owner = self.refresh.get(form.get("refresh_token", ""))
            if owner is None or owner != form.get("client_id"):
                return 400, {}, {"error": "invalid_grant", "error_description": "Refresh token revoked"}
            return 200, {}, self._issue(owner, "user-read-playback-state", with_refresh=False)
        return 400, {}, {"error": "unsupported_grant_type"}

    def web_api(self, method: str, path: str, query: dict[str, str], body: Any) -> tuple[int, dict[str, str], Any]:
        if (method, path) == ("GET", "/me/player/devices"):
            return 200, {}, {"devices": DEVICES}
        if (method, path) == ("GET", "/me/player/currently-playing"):
            if self.playing is None:
                return 204, {}, None
            return 200, {}, {**self.playing, "device": DEVICES[0]}
        if (method, path) == ("GET", "/me/player"):
            return (204, {}, None) if self.playing is None else (200, {}, {**self.playing, "device": DEVICES[0]})
        if (method, path) in (("PUT", "/me/player/play"), ("PUT", "/me/player/pause")):
            return 204, {}, None
        if (method, path) == ("POST", "/me/player/next"):
            if self.queue:
                self.playing = {"item": self.queue.pop(0), "progress_ms": 0, "is_playing": True}
            return 204, {}, None
        if (method, path) == ("GET", "/me/player/queue"):
            return 200, {}, {"currently_playing": (self.playing or {}).get("item"), "queue": self.queue}
        if (method, path) == ("POST", "/me/player/queue"):
            track = TRACKS.get(query.get("uri", "").rsplit(":", 1)[-1])
            if track is None:
                return 400, {}, {"error": {"status": 400, "message": "Invalid track uri"}}
            self.queue.append(track)
            return 204, {}, None
        if (method, path) == ("GET", "/search"):
            words = query.get("q", "").lower()
            items = [t for t in TRACKS.values() if words in str(t["name"]).lower()][: int(query.get("limit", "10"))]
            return 200, {}, {"tracks": {"items": items, "total": len(items)}}
        if method == "GET" and path.startswith("/tracks/") and path[len("/tracks/"):] in TRACKS:
            return 200, {}, TRACKS[path[len("/tracks/"):]]
        if (method, path) == ("GET", "/me/playlists"):
            return 200, {}, {"items": [{"id": "pl1", "name": "Road trip"}], "total": 1}
        return 404, {}, {"error": {"status": 404, "message": "Service not found"}}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def _serve(self, method: str) -> None:
                parsed = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                kind = self.headers.get("Content-Type") or ""
                body: Any = None
                if raw and "x-www-form-urlencoded" in kind:
                    body = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
                elif raw and "json" in kind:
                    body = json.loads(raw)
                elif raw:
                    body = raw.decode("utf-8", "replace")
                bearer = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                path = parsed.path
                with standin.lock:
                    standin.requests.append({"method": method, "path": path, "query": query, "body": body,
                                             "bearer": bearer})
                    if (method, path) == ("GET", "/authorize"):
                        status, headers, payload = standin.authorize(query)
                    elif (method, path) == ("POST", "/api/token"):
                        status, headers, payload = standin.token(body if isinstance(body, dict) else {})
                    elif path.startswith("/v1/"):
                        if bearer not in standin.access:
                            status, headers, payload = 401, {}, {"error": {"status": 401,
                                                                            "message": "The access token expired"}}
                        else:
                            status, headers, payload = standin.web_api(method, path[3:], query, body)
                    else:
                        status, headers, payload = 404, {}, {"error": "not found"}
                data = b"" if payload is None else json.dumps(payload).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                if data:
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._serve("GET")

            def do_POST(self) -> None:
                self._serve("POST")

            def do_PUT(self) -> None:
                self._serve("PUT")

            def do_DELETE(self) -> None:
                self._serve("DELETE")

        return Handler
