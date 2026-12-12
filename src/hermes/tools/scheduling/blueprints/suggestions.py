"""A profile's pending automation offers, compatible with cron/suggestions.json.

Installation may only offer a job. Accept runs the usual scheduling checks and
persists the job before acknowledging the offer. A dismissed key stays dismissed.
"""
import json
import logging
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

from hermes.core import clock, fs
from hermes.core.home import Home
from hermes.core.json import JsonMapping, JsonObject
from hermes.tools.knowledge.skills.manifest import Manifest, read_manifest

log = logging.getLogger(__name__)
MAX_PENDING = 5
type Sheet = list[JsonObject]


def _read(path: Path) -> Sheet:
    body = fs.read_json(path)
    if body is fs.MISSING:
        return []
    rows = body.get("suggestions") if isinstance(body, dict) else body
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("cron/suggestions.json is unreadable. The file has been left unchanged.")
    return rows


@contextmanager
def _editing(home: Home) -> Generator[Sheet]:
    directory = home.mkdir("cron")
    path = directory / "suggestions.json"
    with fs.FileLock(directory / ".suggestions.lock"):
        rows = _read(path)
        before = [dict(row) for row in rows]
        yield rows
        if rows != before:
            fs.write_json(path, {"suggestions": rows, "updated_at": clock.now().isoformat()}, mode=0o600)


def _pending(rows: Sheet) -> Sheet:
    return [row for row in rows if row.get("status") == "pending"]


def pending(home: Home) -> Sheet:
    return _pending(_read(home.path / "cron" / "suggestions.json"))


def _offer(rows: Sheet, source: str, key: str, title: str, description: str, job_spec: JsonMapping) -> bool:
    if any(row.get("dedup_key") == key for row in rows) or len(_pending(rows)) >= MAX_PENDING:
        return False
    rows.append({"id": uuid.uuid4().hex[:12], "title": title, "description": description, "source": source,
                 "job_spec": dict(job_spec), "dedup_key": key, "status": "pending",
                 "created_at": clock.now().isoformat()})
    return True


def seed(home: Home) -> list[str]:
    entries = json.loads(Path(__file__).with_name("starters.json").read_text(encoding="utf-8"))
    with _editing(home) as rows:
        return [item["title"] for item in entries if _offer(rows, "catalog", **item)]


def installed(home: Home, directory: Path) -> bool:
    """A skill with metadata.hermes.blueprint can opt in to a scheduling offer.
    Detecting one must not make an already successful installation fail.
    """
    try:
        manifest = read_manifest(directory / "SKILL.md", lenient=True)
        if not isinstance(manifest, Manifest):
            return False
        meta = manifest.metadata.get("hermes")
        block = meta.get("blueprint") if isinstance(meta, dict) else None
        if block is None:
            return False
        if not isinstance(block, dict) or not isinstance(block.get("schedule"), str) or not block["schedule"].strip():
            raise ValueError("metadata.hermes.blueprint requires a schedule")
        name = manifest.name or directory.name
        schedule = block["schedule"].strip()
        deliver = str(block.get("deliver") or "origin").strip() or "origin"
        spec: JsonObject = {field: block.get(field) for field in ("prompt", "model", "provider", "enabled_toolsets")}
        if spec["enabled_toolsets"] is not None and not isinstance(spec["enabled_toolsets"], list):
            raise ValueError("blueprint.enabled_toolsets must be a list")
        spec.update(name=f"blueprint:{name}", schedule=schedule, skills=[name], deliver=deliver,
                    no_agent=bool(block.get("no_agent")))
        description = f"The '{name}' blueprint runs on schedule {schedule}, delivering to {deliver}."
        with _editing(home) as rows:
            return _offer(rows, "blueprint", f"blueprint:{name}:{schedule}", f"Schedule '{name}'", description, spec)
    except (OSError, ValueError, TypeError) as error:
        log.warning("Skipping automation suggestion for %s: %s", directory.name, error)
        return False


def resolve(home: Home, ref: str, accept: Callable[[str, JsonMapping], str] | None) -> str:
    """Resolve an id, a one-based pending number or a case-insensitive title."""
    with _editing(home) as rows:
        options = _pending(rows)
        choice = next((s for s in options if s.get("id") == ref), None)
        if choice is None and ref.isdecimal() and 1 <= int(ref) <= len(options):
            choice = options[int(ref) - 1]
        if choice is None:
            choice = next((s for s in options if str(s.get("title")).casefold() == ref.casefold()), None)
        if choice is None or not choice.get("id"):
            raise ValueError(f"No pending suggestion matches {ref!r}.")
        choice["resolved_at"] = clock.now().isoformat()
        if accept is None:
            choice["status"] = "dismissed"
            return f"Dismissed {choice.get('title')}."
        spec = choice.get("job_spec")
        if not isinstance(spec, dict):
            raise ValueError("This suggestion has no valid job specification.")
        outcome = accept(str(choice["id"]), spec)
        choice["status"] = "accepted"
        return outcome


def clear(home: Home) -> int:
    with _editing(home) as rows:
        count = len(rows)
        rows[:] = [row for row in rows if row.get("status") != "accepted"]
        return count - len(rows)
