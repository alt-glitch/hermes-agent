"""What the desktop music card and library ask of the machine Hermes runs on (main's dashboard routes, as RPC).

The desktop never reads files itself (it may be connected to a remote Hermes, where the music lives on another
machine), so it asks here, per profile:

- `tracks.list {limit}`: the library (newest first) from the records the tools write, with per-kind totals and what
  this host can convert to;
- `tracks.get {id}`: one track's record plus its lyrics timing and composition plan;
- `tracks.audio {id, format}`: where the track's bytes are, `original` or, when ffmpeg is on this host, `mp3` / `wav` /
  `ogg` / `flac` converted (nothing billed). The answer names a file in the profile's `cache/generated/audio` that the
  client fetches through Hermes' media route: the RPC wire carries at most 1 MiB, so no audio travels in the answer
  (main's routes sent a `data:` URL of up to 60 MB). A converted copy lives in `converted/` there for an hour.

Refusals are `RpcError` with main's words.
"""

import os
import platform
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

from hermes_plugin import JsonValue, RpcCall, RpcError

from . import library

MAX_AUDIO_BYTES = 60 * 1024 * 1024
# Under Hermes' 30 s limit for an RPC method, so a slow conversion reports its own error.
CONVERT_TIMEOUT = 25
CONVERTED_KEEP_SECONDS = 3600
MIME = {"mp3": "audio/mpeg", "opus": "audio/ogg", "ogg": "audio/ogg", "wav": "audio/wav", "flac": "audio/flac",
        "m4a": "audio/mp4", "aac": "audio/aac"}
CONVERSIONS = {"mp3": ["-c:a", "libmp3lame", "-b:a", "192k"], "wav": ["-c:a", "pcm_s16le"],
               "ogg": ["-c:a", "libvorbis", "-q:a", "5"], "flac": ["-c:a", "flac"]}
KINDS = ("song", "stem", "score")

type Params = Mapping[str, JsonValue]


def _host() -> dict[str, JsonValue]:
    ffmpeg = shutil.which("ffmpeg")
    conversions: list[JsonValue] = [*sorted(CONVERSIONS)] if ffmpeg else []
    return {"host": platform.node() or "this machine", "ffmpeg": bool(ffmpeg), "conversions": conversions}


def _view(call: RpcCall, row: library.Row) -> dict[str, JsonValue]:
    path = library.audio_path(call.plugin, row)
    size = None
    if path is not None:
        try:
            size = path.stat().st_size
        except OSError:
            path = None
    name = row.get("file_name")
    ext = name.rsplit(".", 1)[-1] if isinstance(name, str) and name else ""
    return {**row, "ext": ext, "exists": path is not None, "path": str(path) if path else None, "size": size}


def tracks(params: Params, call: RpcCall) -> JsonValue:
    limit = params.get("limit", 500)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5000:
        raise RpcError("limit must be a whole number from 1 to 5000")
    rows = [_view(call, row) for row in library.read_all(call.plugin)]
    totals: dict[str, dict[str, float]] = {}
    for row in rows:
        kind = row.get("kind")
        bucket = totals.setdefault(kind if isinstance(kind, str) and kind in KINDS else "song",
                                   {"count": 0, "bytes": 0, "missing": 0, "seconds": 0.0})
        bucket["count"] += 1
        if isinstance(seconds := row.get("length_seconds"), int | float) and not isinstance(seconds, bool):
            bucket["seconds"] += seconds
        if row["exists"]:
            size = row["size"]
            bucket["bytes"] += size if isinstance(size, int) else 0
        else:
            bucket["missing"] += 1
    # `total` is every record in the file; `readable` the newest ones this answer covers.
    return {**_host(), "tracks": list(rows[:limit]), "readable": len(rows),
            "total": max(len(rows), library.count(call.plugin)),
            "totals": {kind: dict(bucket) for kind, bucket in totals.items()}}


def _record(call: RpcCall, params: Params) -> library.Row:
    track_id = params.get("id")
    if not isinstance(track_id, str) or not library.TRACK_ID.fullmatch(track_id):
        raise RpcError("track id must be 12 hex characters")
    row = library.find(call.plugin, track_id)
    if row is None:
        raise RpcError("no track with that id in this profile")
    return row


def track(params: Params, call: RpcCall) -> JsonValue:
    row = _record(call, params)
    details = library.details(call.plugin, str(row["id"]))
    words = details.get("words_timestamps")
    plan = details.get("composition_plan")
    return {**_host(), "track": _view(call, row), "words": words[:5000] if isinstance(words, list) else [],
            "plan": plan if isinstance(plan, dict) else None}


def _refused(call: RpcCall, row: library.Row) -> str | None:
    """Why a file that is still there is not served: a symlink, or another hard link to it (a backup tool such as
    rsnapshot or `cp -al`). The tools write each file once, so a second link may point anywhere."""
    name = row.get("file_name")
    if not isinstance(name, str) or not library.AUDIO_NAME.fullmatch(name):
        return None
    path = library.audio_dir(call.plugin) / name
    try:
        if path.is_symlink():
            return "the track file was replaced by a symbolic link, so this plugin won't serve it"
        links = path.lstat().st_nlink
    except OSError:
        return None
    if links > 1:
        return ("the track file has another hard link (a backup tool such as rsnapshot or cp -al?), so this plugin "
                "won't serve it; Desktop's own player can still play it from the chat")
    return None


def _converted_dir(call: RpcCall) -> Path:
    folder = library.audio_dir(call.plugin) / "converted"
    folder.mkdir(mode=0o700, exist_ok=True)
    cutoff = time.time() - CONVERTED_KEEP_SECONDS
    for old in folder.iterdir():
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            continue
    return folder


def _convert(call: RpcCall, ffmpeg: str, source: Path, target: str) -> Path:
    fd, out = tempfile.mkstemp(prefix=f"{source.stem}_", suffix=f".{target}", dir=_converted_dir(call))
    os.close(fd)
    done = False
    try:
        proc = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-vn",
             *CONVERSIONS[target], out],
            capture_output=True, timeout=CONVERT_TIMEOUT, check=False)
        if proc.returncode != 0:
            tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"exit {proc.returncode}"]
            raise RpcError(f"ffmpeg could not convert the track: {tail[0][:300]}")
        if os.path.getsize(out) > MAX_AUDIO_BYTES:
            raise RpcError("converted track is over the 60 MB cap")
        done = True
        return Path(out)
    except subprocess.TimeoutExpired:
        raise RpcError(f"ffmpeg took longer than {CONVERT_TIMEOUT} s") from None
    except OSError as exc:
        raise RpcError(f"ffmpeg could not run: {exc.strerror or exc}") from None
    finally:
        if not done:
            Path(out).unlink(missing_ok=True)


def audio(params: Params, call: RpcCall) -> JsonValue:
    row = _record(call, params)
    wanted = params.get("format", "original")
    if wanted != "original" and wanted not in CONVERSIONS:
        raise RpcError(f"format must be original or one of {', '.join(sorted(CONVERSIONS))}")
    gone = "the track file is no longer on the Hermes host"
    path = library.audio_path(call.plugin, row)
    if path is None:
        raise RpcError(_refused(call, row) or gone)
    try:
        too_big = path.stat().st_size > MAX_AUDIO_BYTES
    except OSError:
        raise RpcError(gone) from None
    if too_big:
        raise RpcError("track file is over the 60 MB cap")
    kind = path.suffix.lstrip(".")
    if wanted in ("original", kind):
        served, ext = path, kind
    else:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RpcError("ffmpeg is not installed on the Hermes host, so only the original format can be downloaded")
        served, ext = _convert(call, ffmpeg, path, str(wanted)), str(wanted)
    return {"id": row["id"], "format": ext, "mime": MIME.get(ext, "application/octet-stream"),
            "bytes": served.stat().st_size, "file_name": f"{path.stem}.{ext}", "path": str(served)}
