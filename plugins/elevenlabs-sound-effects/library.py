"""What made each sound: one JSON line per generation in `<profile>/plugin-data/elevenlabs-sound-effects/sounds.jsonl`.

The previous plugin's Desktop sound library and sound card read this file, and earlier sounds are already in
it, so the file, its fields and its encoding stay as they were. Lines are only appended (`O_APPEND`, one
short line per write): the CLI, the gateway and Desktop can generate at once without losing each other's
records. Only the file's name is stored, never a path.
"""

import datetime
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes_plugin import Plugin

FILE_NAME = "sounds.jsonl"
# `duration_seconds` is the length asked for (what ElevenLabs bills; null means automatic), `length_seconds`
# the length of the audio it returned, which can be longer (loops).
FIELDS = ("id", "created_at", "prompt", "duration_seconds", "length_seconds", "loop", "prompt_influence",
          "model", "output_format", "file_name", "bytes", "billed_characters", "session_id")
_LOCK_AT = 0x7FFFFFFF  # Windows: a byte far past any real end of file, locked by writers only


def record(plugin: Plugin, entry: Mapping[str, Any]) -> None:
    """Append one generation. Never raises: the sound is already saved and billed, and a lost library line
    must not turn the call into an error."""
    row = {key: entry.get(key) for key in FIELDS}
    row["created_at"] = row["created_at"] or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    line = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        _append(plugin.data_dir / FILE_NAME, line)
    except OSError:
        pass


def _append(path: Path, line: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        if os.name != "nt":
            os.write(fd, line)
            return
        # Windows emulates O_APPEND with a seek and a write, so two writers can overwrite each other: they
        # take a byte lock first (mandatory there, hence a byte no reader of the records ever reaches).
        import msvcrt  # noqa: PLC0415 -- Windows only

        os.lseek(fd, _LOCK_AT, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # type: ignore[attr-defined]
        try:
            os.lseek(fd, 0, os.SEEK_END)
            os.write(fd, line)
        finally:
            os.lseek(fd, _LOCK_AT, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
    finally:
        os.close(fd)
