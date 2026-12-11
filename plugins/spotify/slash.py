"""The `/spotify` slash command: terse one-line playback control without an agent turn.

One command with subcommands (`play [query]`, `pause`, `skip`, `np`, `queue <track>`); a single `/spotify`
name keeps clear of Hermes' own `/pause` and `/queue`. Each subcommand runs the same tool the model would
and formats one line instead of the tool's JSON. Without a stored login every subcommand answers "not
configured".
"""

from __future__ import annotations

from typing import Any

from hermes_plugin import CommandCall, Plugin

from . import tools
from .client import SpotifyError

NOT_CONFIGURED = "Spotify not configured — run `hermes spotify login`"
PREMIUM_REQUIRED = "Spotify Premium required for playback control"
NOT_PLAYING = "Nothing is playing"
USAGE = "Usage: /spotify play [query] | pause | skip | np | queue <track>"


def _call(plugin: Plugin, tool: str, **args: Any) -> dict[str, Any]:
    """The tool's JSON answer, or `{"error": text}` as the model would have read it."""
    try:
        out = tools.run(tool, {k: v for k, v in args.items() if v is not None}, plugin)
    except tools.NotLoggedIn:
        return {"error": "Spotify not configured"}
    except SpotifyError as error:
        return {"error": str(error)}
    return out if isinstance(out, dict) else {}


def _failure(out: dict[str, Any]) -> str | None:
    """A tool error as its one-line message, or None on success."""
    error = str(out.get("error") or "")
    if not error:
        return None
    lowered = error.lower()
    if "no active device" in lowered or "premium" in lowered or "403" in lowered:
        return PREMIUM_REQUIRED if "premium" in lowered else "No active Spotify device — open Spotify somewhere"
    if "not configured" in lowered or "auth" in lowered or "logged" in lowered or "login" in lowered:
        return NOT_CONFIGURED
    return error


def _title(item: dict[str, Any]) -> str:
    artists = ", ".join(a.get("name", "") for a in item.get("artists") or [] if a.get("name"))
    name = item.get("name") or "Unknown"
    return f"{name} — {artists}" if artists else name


def _clock(ms: int | None) -> str:
    total = max(0, int(ms or 0)) // 1000
    return f"{total // 60}:{total % 60:02d}"


def _top_track(plugin: Plugin, query: str) -> tuple[dict[str, Any] | None, str | None]:
    search = _call(plugin, "spotify_search", query=query, types=["track"], limit=1)
    failed = _failure(search)
    if failed:
        return None, failed
    tracks = (search.get("tracks") or {}).get("items") or []
    return (tracks[0], None) if tracks else (None, f"No track found for {query!r}")


def play(plugin: Plugin, query: str = "") -> str:
    query = (query or "").strip()
    if not query:
        return _failure(_call(plugin, "spotify_playback", action="play")) or "Playback resumed"
    track, failed = _top_track(plugin, query)
    if track is None:
        return failed or ""
    out = _call(plugin, "spotify_playback", action="play", uris=[track.get("uri")])
    return _failure(out) or f"Now playing: {_title(track)}"


def pause(plugin: Plugin, _rest: str = "") -> str:
    return _failure(_call(plugin, "spotify_playback", action="pause")) or "Paused"


def skip(plugin: Plugin, _rest: str = "") -> str:
    failed = _failure(_call(plugin, "spotify_playback", action="next"))
    if failed:
        return failed
    item = _call(plugin, "spotify_playback", action="get_currently_playing").get("item") or {}
    return f"Skipped · next: {_title(item)}" if item else "Skipped"


def nowplaying(plugin: Plugin, _rest: str = "") -> str:
    out = _call(plugin, "spotify_playback", action="get_currently_playing")
    failed = _failure(out)
    if failed:
        return failed
    if not out.get("item"):
        return NOT_PLAYING
    device = (out.get("device") or {}).get("name")
    line = f"▶ {_title(out['item'])} · {_clock(out.get('progress_ms'))} / {_clock(out['item'].get('duration_ms'))}"
    return f"{line} · {device}" if device else line


def queue(plugin: Plugin, query: str = "") -> str:
    query = (query or "").strip()
    if not query:
        return "Usage: /spotify queue <track>"
    track, failed = _top_track(plugin, query)
    if track is None:
        return failed or ""
    out = _call(plugin, "spotify_queue", action="add", uri=track.get("uri"))
    return _failure(out) or f"Queued: {_title(track)}"


_SUBCOMMANDS = {"play": play, "pause": pause, "skip": skip, "np": nowplaying, "queue": queue}


def spotify_command(call: CommandCall) -> str:
    """`/spotify <subcommand> [args]`; an unknown or missing subcommand answers the usage line."""
    name, _, rest = (call.args or "").strip().partition(" ")
    handler = _SUBCOMMANDS.get(name.lower())
    return handler(call.plugin, rest) if handler is not None else USAGE
