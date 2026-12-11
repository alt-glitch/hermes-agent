"""A thin Spotify Web API client over urllib: auth header, one forced refresh on a 401, error wording, and
id/URI normalization. Endpoint paths live with their tools in `tools.py`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from hermes_plugin import Plugin

from .auth import AuthError, resolve_runtime_credentials


class SpotifyError(RuntimeError):
    """A tool failure worded for the model (or the person reading a `/spotify` reply)."""


class SpotifyAuthRequiredError(SpotifyError):
    """The user needs to log in (again) before Spotify can be called."""


class SpotifyAPIError(SpotifyError):
    """Spotify answered with an error status."""

    def __init__(self, message: str, *, status_code: int | None = None, response_body: str | None = None,
                 path: str | None = None) -> None:
        super().__init__(message)
        self.status_code, self.response_body, self.path = status_code, response_body, path


def _empty_204(message: str) -> dict[str, Any]:
    return {"status_code": 204, "empty": True, "message": message}


def _strip_none(payload: dict[str, Any] | None) -> dict[str, Any]:
    return {key: value for key, value in (payload or {}).items() if value is not None}


def _query(params: dict[str, Any] | None) -> str:
    """Query string as httpx wrote it: None dropped, booleans as true/false."""
    return urlencode({k: (str(v).lower() if isinstance(v, bool) else v) for k, v in _strip_none(params).items()})


class SpotifyClient:
    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin
        self._runtime = self._resolve_runtime()

    def _resolve_runtime(self, *, force_refresh: bool = False) -> dict[str, Any]:
        try:
            return resolve_runtime_credentials(self.plugin, force_refresh=force_refresh)
        except AuthError as error:
            raise SpotifyAuthRequiredError(str(error)) from error

    @property
    def base_url(self) -> str:
        return str(self._runtime.get("base_url") or "").rstrip("/")

    def request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                json_body: dict[str, Any] | None = None, allow_retry_on_401: bool = True,
                empty_response: dict[str, Any] | None = None, content: str | None = None,
                content_type: str = "application/json") -> Any:
        """Call the Spotify Web API.

        `content` sends a raw body with `content_type` instead of a JSON body (the playlist-cover endpoint
        takes base64 JPEG data, not JSON). The 401 retry repeats the same body, so a raw upload survives the
        token refresh.
        """
        if content is not None:
            data: bytes | None = content.encode()
        elif json_body is not None:
            data = json.dumps(_strip_none(json_body)).encode()
        else:
            data = None if method == "GET" else b""  # an empty body still says Content-Length: 0
        query = _query(params)
        request = Request(f"{self.base_url}{path}" + (f"?{query}" if query else ""), data=data, method=method,
                          headers={"Authorization": f"Bearer {self._runtime['access_token']}",
                                   "Content-Type": content_type})
        try:
            with urlopen(request, timeout=30.0) as response:
                status, headers, body = response.status, response.headers, response.read()
        except HTTPError as error:
            status, headers, body = error.code, error.headers, error.read()
        if status == 401 and allow_retry_on_401:
            # One forced token refresh, then retry exactly once.
            self._runtime = self._resolve_runtime(force_refresh=True)
            return self.request(method, path, params=params, json_body=json_body, allow_retry_on_401=False,
                                empty_response=empty_response, content=content, content_type=content_type)
        text = body.decode("utf-8", "replace")
        if status >= 400:
            detail = text.strip()
            message = _friendly_spotify_error_message(status_code=status, detail=_error_detail(text, fallback=detail),
                                                      path=path, retry_after=headers.get("Retry-After"))
            raise SpotifyAPIError(message, status_code=status, response_body=detail, path=path)
        if status == 204 or not body:
            return empty_response or {"success": True, "status_code": status, "empty": True}
        if "application/json" in (headers.get("Content-Type") or ""):
            return json.loads(text)
        return {"success": True, "text": text}

    # -- player: reads return an explanatory payload instead of a bare 204 --------

    def get_playback_state(self, *, market: str | None = None) -> Any:
        return self.request("GET", "/me/player", params={"market": market}, empty_response=_empty_204(
            "No active Spotify playback session was found. Open Spotify on a device and start playback, or "
            "transfer playback to an available device."))

    def get_currently_playing(self, *, market: str | None = None) -> Any:
        return self.request("GET", "/me/player/currently-playing", params={"market": market},
                            empty_response=_empty_204(
                                "Spotify is not currently playing anything. Start playback in Spotify and try again."))


def _error_detail(text: str, *, fallback: str) -> str:
    """Prefer Spotify's `{"error": {"message": ...}}` (or `{"error": "..."}`) body over raw text."""
    detail = fallback
    try:
        error = json.loads(text).get("error")
    except (ValueError, AttributeError):
        return detail.strip()
    if isinstance(error, dict):
        detail = str(error.get("message") or detail)
    elif isinstance(error, str):
        detail = error
    return detail.strip()


def _friendly_spotify_error_message(*, status_code: int, detail: str, path: str, retry_after: str | None) -> str:
    is_playback_path = path.startswith("/me/player")
    if status_code == 401:
        return "Spotify authentication failed or expired. Run `hermes spotify login` again."
    if status_code == 403:
        if is_playback_path:
            return ("Spotify rejected this playback request. Playback control usually requires a Spotify Premium "
                    "account and an active Spotify Connect device.")
        if "scope" in detail.lower() or "permission" in detail.lower():
            return ("Spotify rejected the request because the current auth scope is insufficient. Re-run "
                    "`hermes spotify login` to refresh permissions.")
        return "Spotify rejected the request. The account may not have permission for this action."
    if status_code == 404:
        return ("Spotify could not find an active playback device or player session for this request."
                if is_playback_path else "Spotify resource not found.")
    if status_code == 429:
        return "Spotify rate limit exceeded." + (f" Retry after {retry_after} seconds." if retry_after else "")
    return detail or f"Spotify API request failed with status {status_code}."


def _check_type(item_type: str, expected_type: str | None) -> None:
    if expected_type and item_type != expected_type:
        raise SpotifyError(f"Expected a Spotify {expected_type}, got {item_type}.")


def _url_parts(value: str) -> list[str]:
    parts = [part for part in urlparse(value).path.split("/") if part]
    # Localized web players share /intl-<locale>/<type>/<id> (intl-de, intl-pt-br): drop the locale.
    return parts[1:] if parts and parts[0].startswith("intl-") else parts


def normalize_spotify_id(value: str, expected_type: str | None = None) -> str:
    """Accept a bare id, `spotify:<type>:<id>` URI, or open.spotify.com URL; return the id."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise SpotifyError("Spotify id/uri/url is required.")
    # (type, id) segments of a URI or URL; a bare id (or malformed ref) has no segments and passes through.
    parts = cleaned.split(":")[1:] if cleaned.startswith("spotify:") else []
    if len(parts) < 2 and "open.spotify.com" in cleaned:
        parts = _url_parts(cleaned)
    if len(parts) >= 2:
        _check_type(parts[0], expected_type)
        return parts[1]
    return cleaned


def spotify_uri_type(value: str) -> str | None:
    """The item type encoded in a Spotify URI/URL, or None for a bare id."""
    cleaned = (value or "").strip()
    if cleaned.startswith("spotify:"):
        parts = cleaned.split(":")
        if len(parts) >= 3 and parts[1]:
            return parts[1]
    elif "open.spotify.com" in cleaned:
        parts = _url_parts(cleaned)
        if len(parts) >= 2:
            return parts[0]
    return None


def normalize_spotify_uri(value: str, expected_type: str | None = None) -> str:
    """Like normalize_spotify_id but returns a URI; bare ids need *expected_type* to become one."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise SpotifyError("Spotify URI/url/id is required.")
    if cleaned.startswith("spotify:"):
        parts = cleaned.split(":")
        if expected_type and len(parts) >= 3:
            _check_type(parts[1], expected_type)
        return cleaned
    item_id = normalize_spotify_id(cleaned, expected_type)
    return f"spotify:{expected_type}:{item_id}" if expected_type else cleaned


def normalize_spotify_uris(values: Iterable[str], expected_type: str | None = None) -> list[str]:
    """Normalize each value, dropping duplicates while keeping first-seen order."""
    uris = list(dict.fromkeys(normalize_spotify_uri(str(value), expected_type) for value in values))
    if not uris:
        raise SpotifyError("At least one Spotify item is required.")
    return uris
