"""What made each track: one JSON line per file in `tracks.jsonl` in the plugin's data folder, the bulky parts of a
song (composition plan, word timestamps, song metadata) in `details/<id>.json` beside it.

The folder is `plugin.data_dir`, which is the previous Hermes's `plugin-data/agent-plugin-elevenlabs-music-cb9c7304/`
for a profile that had the earlier plugin, so its library, stems/upload lookups and edit parents carry over.
Appended, never rewritten: concurrent generations from the CLI, the gateway and the desktop never lose each other's
lines, and a torn last line is skipped on read. Only the file NAME is stored; it resolves under the profile's own
`cache/generated/audio`, so a record never points outside that folder.
"""

import datetime
import json
import logging
import os
import re
import uuid
from collections.abc import Mapping
from pathlib import Path

from hermes_plugin import JsonValue, Plugin

log = logging.getLogger(__name__)
FILE_NAME = "tracks.jsonl"
TRACK_ID = re.compile(r"[0-9a-f]{12}")
AUDIO_NAME = re.compile(
    r"(?:music|stem|score)_[a-z0-9-]{1,48}_\d{8}_\d{6}_[0-9a-f]{12}\.(?:mp3|opus|wav|flac|m4a|aac|ogg)")
TAIL_BYTES = 4 * 1024 * 1024
FIELDS = ("id", "created_at", "kind", "tool", "title", "prompt", "description", "genres", "languages",
          "explicit", "model", "instrumental", "finetune_id", "seed", "requested_seconds", "length_seconds",
          "output_format", "file_name", "bytes", "song_id", "stored_for_editing", "parent_id", "stem",
          "session_id")

type Row = dict[str, JsonValue]


def audio_dir(plugin: Plugin) -> Path:
    return plugin.cache_dir("generated/audio")


def record(plugin: Plugin, entry: Mapping[str, JsonValue], details: Mapping[str, JsonValue] | None = None) -> None:
    """Append one track (and write its details). Never fails the call: the audio is already saved and billed, so a
    lost library line is logged, not raised."""
    row: Row = {key: entry.get(key) for key in FIELDS}
    row["created_at"] = row["created_at"] or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
    try:
        folder = plugin.data_dir
        if details:
            target = folder / "details"
            target.mkdir(parents=True, exist_ok=True)
            temp = target / f".{row['id']}.{uuid.uuid4().hex[:6]}.tmp"
            temp.write_text(json.dumps(details, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, target / f"{row['id']}.json")
        fd = os.open(folder / FILE_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
    except OSError as exc:
        log.warning("elevenlabs-music: the library line for %s was not written (%s)", row["id"], exc)


def details(plugin: Plugin, track_id: str) -> Row:
    """The track's composition plan, word timestamps and song metadata ({} when there are none)."""
    if not TRACK_ID.fullmatch(track_id):
        return {}
    try:
        value = json.loads((plugin.data_dir / "details" / f"{track_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def read_all(plugin: Plugin) -> list[Row]:
    """Every readable record, newest first, one per id (the last 4 MB of the file)."""
    try:
        with open(plugin.data_dir / FILE_NAME, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - TAIL_BYTES))
            raw = handle.read()
    except OSError:
        return []
    lines = raw.split(b"\n")
    if size > TAIL_BYTES and lines:
        lines = lines[1:]  # the read started mid-file: the first line may be partial
    seen: set[str] = set()
    rows: list[Row] = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        track_id = row.get("id") if isinstance(row, dict) else None
        if not isinstance(track_id, str) or not TRACK_ID.fullmatch(track_id) or track_id in seen:
            continue
        seen.add(track_id)
        rows.append({key: row.get(key) for key in FIELDS})
    return rows


def count(plugin: Plugin) -> int:
    """How many lines the file holds, older ones past the read window included."""
    try:
        with open(plugin.data_dir / FILE_NAME, "rb") as handle:
            return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))
    except OSError:
        return 0


def find(plugin: Plugin, track_id: str) -> Row | None:
    if not TRACK_ID.fullmatch(track_id):
        return None
    return next((row for row in read_all(plugin) if row["id"] == track_id), None)


def audio_path(plugin: Plugin, row: Mapping[str, JsonValue]) -> Path | None:
    """The record's file inside `cache/generated/audio`, or None when the name is not one this plugin writes, the
    file is gone, it resolves (a symlink) outside the folder, or it is hard-linked."""
    name = row.get("file_name")
    if not isinstance(name, str) or not AUDIO_NAME.fullmatch(name):
        return None
    root = audio_dir(plugin)
    try:
        resolved = (root / name).resolve(strict=True)
        if resolved.parent != root.resolve(strict=True) or not resolved.is_file() or resolved.stat().st_nlink > 1:
            return None
    except (OSError, RuntimeError):
        return None
    return resolved
