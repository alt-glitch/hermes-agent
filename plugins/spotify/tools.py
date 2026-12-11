"""The seven Spotify tools. Their names, descriptions and schemas are in `plugin.toml`.

Each tool routes `args["action"]` through a table whose entries are `(client, args, action) -> result`; a
result is the JSON the model gets, and a failure is a `SpotifyError` whose text the model gets as the
tool's error. `run` is the whole tool as data (the `/spotify` command uses it too); the seven handlers
Hermes calls turn its failures into `ToolError`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hermes_plugin import Plugin, ToolCall, ToolError

from .client import (
    SpotifyAuthRequiredError,
    SpotifyClient,
    SpotifyError,
    normalize_spotify_id,
    normalize_spotify_uri,
    normalize_spotify_uris,
    spotify_uri_type,
)
from .cover import cover_content_type, resolve_cover_image

Handler = Callable[[SpotifyClient, dict[str, Any], str], Any]


class NotLoggedIn(Exception):
    """No usable login when the tool started (the client could not be made)."""


# Item types Spotify's queue endpoint accepts.
_QUEUEABLE_TYPES = {"track", "episode"}

# Message shown when a playback-changing command has no device to act on. The API answers 403 for these,
# which reads as a permissions problem rather than the actual cause: nothing is playing anywhere.
_NO_ACTIVE_DEVICE = ("No active Spotify playback device is available. Use `spotify_devices` to list devices, "
                     "then transfer playback before retrying.")


def _coerce_queueable_spotify_uri(value: str) -> str:
    """A queue target as `spotify:track:<id>` or `spotify:episode:<id>`: a typed URI or URL keeps its own
    type, a bare id (the search-result case) is a track, and types Spotify cannot queue are refused here."""
    item_type = spotify_uri_type(value) or "track"
    if item_type.lower() not in _QUEUEABLE_TYPES:
        raise SpotifyError(f"Spotify can only queue a track or an episode, got {item_type}.")
    return normalize_spotify_uri(value, item_type.lower())


def _has_active_device(client: SpotifyClient) -> bool:
    devices = client.request("GET", "/me/player/devices") or {}
    return any(bool(device.get("is_active")) for device in devices.get("devices") or [])


def _required(value: Any, message: str) -> Any:
    if value is None:
        raise SpotifyError(message)
    return value


def _nonblank(raw: Any, message: str) -> str:
    value = str(raw or "").strip()
    if not value:
        raise SpotifyError(message)
    return value


def _coerce_bool(raw: Any, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        if cleaned in {"1", "true", "yes", "on"}:
            return True
        if cleaned in {"0", "false", "no", "off"}:
            return False
    return default


def _as_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    return [str(item).strip() for item in items if str(item).strip()]


def _offset(args: dict[str, Any]) -> int:
    return max(0, int(args.get("offset") or 0))


def _limit(args: dict[str, Any], default: int = 20) -> int:
    """Clamp `limit` to Spotify's 1..50 window; non-numeric input falls back to *default*."""
    try:
        value = int(args["limit"])
    except Exception:
        value = default
    return max(1, min(50, value))


def _ok(action: str, result: Any, **extra: Any) -> dict[str, Any]:
    return {"success": True, "action": action, **extra, "result": result}


# -- the default device ---------------------------------------------------------------------------------

# Playback and queue actions that target a device, and so honour the configured default.
_DEVICE_ACTIONS = {
    "spotify_playback": {"play", "pause", "next", "previous", "seek", "set_repeat", "set_shuffle", "set_volume"},
    "spotify_queue": {"add"},
}


def _resolve_default_device(client: SpotifyClient, args: dict[str, Any]) -> dict[str, Any]:
    """Fill in `device_id` from the `default_device_name` setting. An explicit `device_id` wins; with no
    default the arguments are unchanged (Spotify's own choice); a default that is offline is an error."""
    if args.get("device_id"):
        return args
    wanted = str(client.plugin.settings.get("default_device_name") or "").strip()
    if not wanted:
        return args
    payload = client.request("GET", "/me/player/devices") or {}
    listed = payload.get("devices") if isinstance(payload, dict) else None
    devices = [device for device in (listed or []) if isinstance(device, dict)]
    for device in devices:
        if str(device.get("name") or "").strip().lower() == wanted.lower() and device.get("id"):
            return {**args, "device_id": device.get("id")}
    available = ", ".join(f"{device.get('name')} (id {device.get('id')})" for device in devices
                          if device.get("name")) or "none"
    raise SpotifyError(f'Configured default device "{wanted}" is offline. Available devices: {available}. '
                       "Pass device_id explicitly to use a different one.")


def _prepare_default_device(tool_name: str) -> Callable[[SpotifyClient, dict[str, Any]], dict[str, Any]]:
    targeted = _DEVICE_ACTIONS[tool_name]

    def prepare(client: SpotifyClient, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        return _resolve_default_device(client, args) if action in targeted else args
    return prepare


class _Dispatcher:
    """A tool that routes `args['action']` through *table*. *prepare* runs before the action lookup, so its
    validation errors surface even for unknown actions; *prepare_with_client* is the same, for a step that
    has to call the API."""

    def __init__(self, tool_name: str, default: str, table: dict[str, Handler],
                 prepare: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
                 prepare_with_client: Callable[[SpotifyClient, dict[str, Any]], dict[str, Any]] | None = None) -> None:
        self.tool_name, self.default, self.table = tool_name, default, table
        self.prepare, self.prepare_with_client = prepare, prepare_with_client

    def __call__(self, client: SpotifyClient, args: dict[str, Any]) -> Any:
        action = str(args.get("action") or self.default).strip().lower()
        if self.prepare is not None:
            args = self.prepare(args)
        if self.prepare_with_client is not None:
            args = self.prepare_with_client(client, args)
        handler = self.table.get(action)
        if handler is None:
            raise SpotifyError(f"Unknown {self.tool_name} action: {action}")
        return handler(client, args, action)


# -- spotify_playback -----------------------------------------------------------------------------------

# action -> (flag key reported False, fallback message) when Spotify returns 204/empty.
_EMPTY_PLAYBACK = {
    "get_currently_playing": ("is_playing", "Spotify is not currently playing anything."),
    "get_state": ("has_active_device", "No active Spotify playback session was found.")}


def _pb_read(fetch: Callable[..., Any], args: dict[str, Any], action: str) -> Any:
    payload = fetch(market=args.get("market"))
    if isinstance(payload, dict) and payload.get("empty"):
        flag, fallback = _EMPTY_PLAYBACK[action]
        payload = {"success": True, "action": action, flag: False, "status_code": payload.get("status_code", 204),
                   "message": payload.get("message") or fallback}
    return payload


_CONTEXT_TYPES = (("album", "spotify:album:", "/album/"), ("playlist", "spotify:playlist:", "/playlist/"),
                  ("artist", "spotify:artist:", "/artist/"))


def _pb_device_guard(client: SpotifyClient, args: dict[str, Any]) -> None:
    """Without its own `device_id` a playback-changing command needs an active device; Spotify answers 403
    ("insufficient client scope") rather than naming the real problem."""
    if not args.get("device_id") and not _has_active_device(client):
        raise SpotifyError(_NO_ACTIVE_DEVICE)


def _pb_play_tracks(client: SpotifyClient, args: dict[str, Any], action: str, uris: list[str]) -> Any:
    """Play a bare list of tracks: the first inside its album, the rest queued behind it (Spotify's desktop
    client answers `{"uris": [...]}` with 204 but plays nothing; requests with a context still play)."""
    device = {"device_id": args.get("device_id")}
    # from_token returns the copy playable in the user's market (relinked id and album).
    track = client.request("GET", f"/tracks/{normalize_spotify_id(uris[0], 'track')}", params={"market": "from_token"})
    body = {"context_uri": track["album"]["uri"], "offset": {"uri": track["uri"]},
            "position_ms": args.get("position_ms")}
    result = client.request("PUT", "/me/player/play", params=device, json_body=body)
    for uri in uris[1:]:
        client.request("POST", "/me/player/queue", params={"uri": uri, **device})
    return _ok(action, result, started=track["uri"], context_uri=body["context_uri"], queued=uris[1:])


def _pb_play(client: SpotifyClient, args: dict[str, Any], action: str) -> Any:
    _pb_device_guard(client, args)
    offset = args.get("offset")
    payload_offset = {k: v for k, v in offset.items() if v is not None} if isinstance(offset, dict) else None
    uris = normalize_spotify_uris(_as_list(args.get("uris")), "track") if args.get("uris") else None
    if uris and not args.get("context_uri"):
        return _pb_play_tracks(client, args, action, uris)
    context_uri = None
    if args.get("context_uri"):
        raw = str(args.get("context_uri"))
        # Infer the context type so mismatches raise; unknown kinds pass through unchecked.
        context_type = next((t for t, prefix, frag in _CONTEXT_TYPES if raw.startswith(prefix) or frag in raw), None)
        context_uri = normalize_spotify_uri(raw, context_type)
    body = {"context_uri": context_uri, "uris": uris, "offset": payload_offset, "position_ms": args.get("position_ms")}
    return _ok(action, client.request("PUT", "/me/player/play", params={"device_id": args.get("device_id")},
                                      json_body=body))


def _pb_cmd(client: SpotifyClient, args: dict[str, Any], action: str, method: str, path: str, **extra: Any) -> Any:
    """Player command whose only free argument is `device_id` (*extra* = fixed params)."""
    _pb_device_guard(client, args)
    return _ok(action, client.request(method, path, params={**extra, "device_id": args.get("device_id")}))


def _pb_device_cmd(method: str, path: str) -> Handler:
    return lambda c, a, act: _pb_cmd(c, a, act, method, path)


def _pb_required_param(path: str, param: str, convert: Callable[[Any], Any]) -> Handler:
    """PUT *path* with `param` (required, converted) plus device_id."""
    return lambda c, a, act: _pb_cmd(c, a, act, "PUT", path, **{
        param: convert(_required(a.get(param), f"{param} is required for action='{act}'"))})


def _pb_repeat_state(args: dict[str, Any]) -> str:
    state = str(args.get("state") or "").strip().lower()
    if state not in {"track", "context", "off"}:
        raise SpotifyError("state must be one of: track, context, off")
    return state


def _pb_recently_played(client: SpotifyClient, args: dict[str, Any], action: str) -> Any:
    after, before = args.get("after"), args.get("before")
    if after is not None and before is not None:
        raise SpotifyError("Provide only one of 'after' or 'before'")
    params = {"limit": _limit(args), "after": int(after) if after is not None else None,
              "before": int(before) if before is not None else None}
    return client.request("GET", "/me/player/recently-played", params=params)


_playback = _Dispatcher("spotify_playback", "get_state", {
    "get_state": lambda c, a, act: _pb_read(c.get_playback_state, a, act),
    "get_currently_playing": lambda c, a, act: _pb_read(c.get_currently_playing, a, act),
    "play": _pb_play,
    "pause": _pb_device_cmd("PUT", "/me/player/pause"),
    "next": _pb_device_cmd("POST", "/me/player/next"),
    "previous": _pb_device_cmd("POST", "/me/player/previous"),
    "seek": _pb_required_param("/me/player/seek", "position_ms", int),
    "set_repeat": lambda c, a, act: _pb_cmd(c, a, act, "PUT", "/me/player/repeat", state=_pb_repeat_state(a)),
    "set_shuffle": lambda c, a, act: _pb_cmd(c, a, act, "PUT", "/me/player/shuffle",
                                             state=str(_coerce_bool(a.get("state"))).lower()),
    "set_volume": _pb_required_param("/me/player/volume", "volume_percent", lambda v: max(0, min(100, int(v)))),
    "recently_played": _pb_recently_played,
}, prepare_with_client=_prepare_default_device("spotify_playback"))


# -- spotify_devices / spotify_queue / spotify_search ---------------------------------------------------

_devices = _Dispatcher("spotify_devices", "list", {
    "list": lambda c, a, act: c.request("GET", "/me/player/devices"),
    "transfer": lambda c, a, act: _ok(act, c.request("PUT", "/me/player", json_body={
        "device_ids": [_nonblank(a.get("device_id"), "device_id is required for action='transfer'")],
        "play": _coerce_bool(a.get("play"))})),
})


def _queue_add(client: SpotifyClient, args: dict[str, Any], action: str) -> Any:
    # Validate the input before the device lookup, so a bad URI never costs an API call.
    uri = _coerce_queueable_spotify_uri(str(args.get("uri") or ""))
    _pb_device_guard(client, args)
    return _ok(action, client.request("POST", "/me/player/queue",
                                      params={"uri": uri, "device_id": args.get("device_id")}), uri=uri)


_queue = _Dispatcher("spotify_queue", "get", {
    "get": lambda c, a, act: c.request("GET", "/me/player/queue"), "add": _queue_add},
    prepare_with_client=_prepare_default_device("spotify_queue"))

_SEARCH_TYPES = {"album", "artist", "playlist", "track", "show", "episode", "audiobook"}


def _search(client: SpotifyClient, args: dict[str, Any]) -> Any:
    query = str(args.get("query") or "").strip()
    if not query:
        raise SpotifyError("query is required")
    raw_types = _as_list(args.get("types") or args.get("type") or ["track"])
    search_types = [value.lower() for value in raw_types if value.lower() in _SEARCH_TYPES]
    if not search_types:
        raise SpotifyError("types must contain one or more of: album, artist, playlist, track, show, episode, "
                           "audiobook")
    params = {"q": query, "type": ",".join(search_types), "limit": _limit(args, 10), "offset": _offset(args),
              "market": args.get("market"), "include_external": args.get("include_external")}
    return client.request("GET", "/search", params=params)


# -- spotify_playlists ----------------------------------------------------------------------------------

def _page_params(args: dict[str, Any]) -> dict[str, Any]:
    return {"limit": _limit(args), "offset": _offset(args), "market": args.get("market")}


def _playlist_path(args: dict[str, Any], suffix: str = "") -> str:
    return f"/playlists/{normalize_spotify_id(str(args.get('playlist_id') or ''), 'playlist')}{suffix}"


_playlists = _Dispatcher("spotify_playlists", "list", {
    "list": lambda c, a, act: c.request("GET", "/me/playlists", params={"limit": _limit(a), "offset": _offset(a)}),
    "get": lambda c, a, act: c.request("GET", _playlist_path(a), params={"market": a.get("market")}),
    # get embeds only the first 100 items and takes no paging params; items pages past that.
    "items": lambda c, a, act: c.request("GET", _playlist_path(a, "/items"), params=_page_params(a)),
    "create": lambda c, a, act: c.request("POST", "/me/playlists", json_body={
        "name": _nonblank(a.get("name"), "name is required for action='create'"),
        "public": _coerce_bool(a.get("public")),
        "collaborative": _coerce_bool(a.get("collaborative")), "description": a.get("description")}),
    "add_items": lambda c, a, act: c.request("POST", _playlist_path(a, "/items"), json_body={
        "uris": normalize_spotify_uris(_as_list(a.get("uris"))), "position": a.get("position")}),
    "remove_items": lambda c, a, act: c.request("DELETE", _playlist_path(a, "/items"), json_body={
        "items": [{"uri": u} for u in normalize_spotify_uris(_as_list(a.get("uris")))],
        "snapshot_id": a.get("snapshot_id")}),
    "update_details": lambda c, a, act: c.request("PUT", _playlist_path(a), json_body={
        "name": a.get("name"), "public": a.get("public"), "collaborative": a.get("collaborative"),
        "description": a.get("description")}),
    "upload_cover": lambda c, a, act: c.request(
        "PUT", _playlist_path(a, "/images"), content=resolve_cover_image(str(a.get("image_url") or "")),
        content_type=cover_content_type(), empty_response={"success": True, "action": act, "status_code": 202}),
})


# -- spotify_albums -------------------------------------------------------------------------------------

def _prepare_album(args: dict[str, Any]) -> dict[str, Any]:
    album = normalize_spotify_id(str(args.get("album_id") or args.get("id") or ""), "album")
    return {**args, "_path": f"/albums/{album}"}


_albums = _Dispatcher("spotify_albums", "get", {
    "get": lambda c, a, act: c.request("GET", a["_path"], params={"market": a.get("market")}),
    "tracks": lambda c, a, act: c.request("GET", a["_path"] + "/tracks", params=_page_params(a)),
}, prepare=_prepare_album)


# -- spotify_library: saved tracks + saved albums, selected by `kind` -----------------------------------

def _lib_remove_uris(args: dict[str, Any]) -> str:
    item_type = args["_item_type"]
    ids = [normalize_spotify_id(item, item_type) for item in _as_list(args.get("ids") or args.get("items"))]
    found = _required(ids or None, "ids/items is required for action='remove'")
    return ",".join(f"spotify:{item_type}:{i}" for i in found)


_library_actions = _Dispatcher("spotify_library", "list", {
    "list": lambda c, a, act: c.request("GET", f"/me/{a['kind']}", params=_page_params(a)),
    "save": lambda c, a, act: c.request("PUT", "/me/library", params={
        "uris": ",".join(normalize_spotify_uris(_as_list(a.get("uris") or a.get("items")), a["_item_type"]))}),
    "remove": lambda c, a, act: c.request("DELETE", "/me/library", params={"uris": _lib_remove_uris(a)}),
})


def _library(client: SpotifyClient, args: dict[str, Any]) -> Any:
    kind = str(args.get("kind") or "").strip().lower()
    if kind not in {"tracks", "albums"}:
        raise SpotifyError("kind must be one of: tracks, albums")
    return _library_actions(client, {**args, "kind": kind, "_item_type": kind[:-1]})  # tracks->track


_TOOLS: dict[str, Callable[[SpotifyClient, dict[str, Any]], Any]] = {
    "spotify_playback": _playback, "spotify_devices": _devices, "spotify_queue": _queue, "spotify_search": _search,
    "spotify_playlists": _playlists, "spotify_albums": _albums, "spotify_library": _library,
}


def run(tool: str, args: dict[str, Any], plugin: Plugin) -> Any:
    """Tool *tool*'s answer. Raises NotLoggedIn when there is no usable login, else SpotifyError with the
    text the model reads (an unexpected failure is worded as `Spotify tool failed: <type>: <reason>`)."""
    try:
        client = SpotifyClient(plugin)
    except SpotifyAuthRequiredError as error:
        raise NotLoggedIn(str(error)) from None
    try:
        return _TOOLS[tool](client, dict(args))
    except SpotifyError:
        raise
    except Exception as error:
        raise SpotifyError(f"Spotify tool failed: {type(error).__name__}: {error}") from error


def _answer(tool: str, args: dict[str, Any], call: ToolCall) -> Any:
    try:
        return run(tool, args, call.plugin)
    except NotLoggedIn as error:
        # Worded as the previous host worded a login failure it caught around the tool.
        raise ToolError(f"Tool execution failed: SpotifyAuthRequiredError: {error}") from None
    except SpotifyError as error:
        raise ToolError(str(error)) from None


def spotify_playback(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_playback", args, call)


def spotify_devices(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_devices", args, call)


def spotify_queue(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_queue", args, call)


def spotify_search(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_search", args, call)


def spotify_playlists(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_playlists", args, call)


def spotify_albums(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_albums", args, call)


def spotify_library(args: dict[str, Any], call: ToolCall) -> Any:
    return _answer("spotify_library", args, call)
