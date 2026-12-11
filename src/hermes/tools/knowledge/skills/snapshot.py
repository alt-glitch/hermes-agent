"""Parsed SKILL.md records kept at ``<home>/.skills_prompt_snapshot.json``, so a session open
stats the skill files instead of parsing every one.

A record is reused only while its file's stat stamp (device, inode, size, mtime, ctime) is the one
it was parsed from. A file changed within ``SETTLE_NS`` of the scan is never stored: a second
same-size write inside one timestamp tick would leave the stamp unchanged (git's "racily clean"
rule). Everything that can change without a file changing (host gates, the disabled set, the
session's tools, the description clip) is applied after the records are read, so none of it is
cached.

The file's ``version`` is a string; `main` keeps its own snapshot at this path and accepts only
``version == 5``, so a home shared with `main` rebuilds on either side instead of misreading.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.fs import read_json, write_json
from hermes.tools.knowledge.skills.catalog import SkillRecord, read_record
from hermes.tools.knowledge.skills.manifest import ManifestError

logger = logging.getLogger(__name__)

SNAPSHOT_NAME = ".skills_prompt_snapshot.json"
VERSION = "hermes-skill-records/1"  # bump when SkillRecord or the parse behind it changes
SETTLE_NS = 2_000_000_000  # coarser than any filesystem's timestamp tick (FAT: 2 s)


def _stamp(st: os.stat_result) -> list[int]:
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected a string, not {type(value).__name__}")
    return value


def _texts(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise TypeError(f"expected a list, not {type(value).__name__}")
    return tuple(map(_text, value))


def _encode(parsed: SkillRecord | ManifestError) -> dict[str, Any]:
    if isinstance(parsed, ManifestError):
        return {"rejected": parsed.reason}
    return {"name": parsed.name, "description": parsed.description, "summary": parsed.summary,
            "platforms": list(parsed.platforms), "environments": list(parsed.environments),
            "requires_apps": list(parsed.requires_apps),
            "conditions": {k: list(v) for k, v in parsed.conditions.items()}}


def _decode(row: dict[str, Any]) -> SkillRecord | ManifestError:
    """Raises KeyError/TypeError on a row this code did not write."""
    if "rejected" in row:
        return ManifestError(_text(row["rejected"]))
    conditions = row["conditions"]
    if not isinstance(conditions, dict):
        raise TypeError("conditions must be an object")
    return SkillRecord(
        name=_text(row["name"]), description=_text(row["description"]), summary=_text(row["summary"]),
        platforms=_texts(row["platforms"]), environments=_texts(row["environments"]),
        requires_apps=_texts(row["requires_apps"]), conditions={_text(k): _texts(v) for k, v in conditions.items()})


@dataclass(slots=True)
class RecordCache:
    """One scan's view of the snapshot: `read` is `load_catalog`'s reader, `save` publishes what it saw."""

    path: Path
    settle_ns: int = SETTLE_NS
    started_ns: int = field(default_factory=time.time_ns)
    old: dict[str, Any] = field(default_factory=dict)
    new: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def open(cls, path: Path, *, settle_ns: int = SETTLE_NS) -> RecordCache:
        """Missing, corrupt, `main`'s or another version's file: an empty cache (everything is parsed)."""
        started = time.time_ns()  # before any stat: a change after this cannot carry an older stamp
        try:
            data = read_json(path)
        except OSError as e:
            logger.debug("skills snapshot %s unreadable: %s", path, e)
            data = None
        files = data.get("files") if isinstance(data, dict) and data.get("version") == VERSION else None
        return cls(path, settle_ns, started, files if isinstance(files, dict) else {})

    def read(self, md: Path, st: os.stat_result) -> SkillRecord | ManifestError:
        key, stamp = str(md), _stamp(st)
        row = self.old.get(key)
        parsed: SkillRecord | ManifestError | None = None
        if isinstance(row, dict) and row.get("stat") == stamp and isinstance(row.get("record"), dict):
            try:
                parsed = _decode(row["record"])
            except (KeyError, TypeError) as e:
                logger.debug("skills snapshot row for %s ignored: %s", key, e)
        if parsed is None:
            parsed = read_record(md, st)
        if max(st.st_mtime_ns, st.st_ctime_ns) < self.started_ns - self.settle_ns:
            self.new[key] = {"stat": stamp, "record": _encode(parsed)}
        return parsed

    def save(self) -> None:
        """Rewrite the file only when the scan saw something other than what it holds."""
        if self.new == self.old:
            return
        try:
            write_json(self.path, {"version": VERSION, "files": self.new}, indent=None)
        except OSError as e:
            logger.debug("skills snapshot %s not written: %s", self.path, e)
