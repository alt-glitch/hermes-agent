"""skill_manage's `operations` array applied atomically: every op is checked before anything is written,
every touched skill is copied aside first, and a failing op puts all of them back (a skill the batch
created is removed)."""
from __future__ import annotations

import contextlib
import json
import os
import posixpath
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import atomic_write
from hermes.tools.knowledge.skills import edits as edit

BATCHABLE = ("create", "patch", "remove_file", "write_file")
MAX_OPS = 20
_ADVISORY = ("lint_warnings", "lint_hint")
_REQUIRED: dict[str, tuple[tuple[str, bool, str], ...]] = {   # (key, None-only counts as missing, message)
    "create": (("content", False, "content is required for 'create'. Provide the full SKILL.md text (frontmatter + "
                                  "body)."),),
    "edit": (("content", False, "content is required for a full rewrite. Provide the full updated SKILL.md text."),),
    "write_file": (("file_path", False, "file_path is required for 'write_file'. Example: 'references/api-guide.md'"),
                   ("file_content", True, "file_content is required for 'write_file'.")),
    "remove_file": (("file_path", False, "file_path is required for 'remove_file'."),),
}
_SLOT_OWNER = {"content": "create (and a full-rewrite patch)", "new_string": "a targeted patch (with old_string)",
               "file_content": "write_file"}
_SLOTS_READ = {"create": (("content",), "'content'"), "edit": (("content",), "'content'"),
               "patch": (("content", "new_string"),
                         "old_string/new_string (targeted) or 'content' (full rewrite, last resort)"),
               "write_file": (("file_content",), "'file_content'")}


def _misplaced(action: str, op: Mapping[str, Any]) -> str:
    """Name the text slot an op filled that its action never reads, and where that text belongs."""
    if action not in _SLOTS_READ:
        return ""
    reads, destination = _SLOTS_READ[action]
    stray = [k for k in _SLOT_OWNER if k not in reads and op.get(k) is not None]
    if not stray:
        return ""
    carried = " and ".join(f"'{k}' (that key is for {_SLOT_OWNER[k]})" for k in stray)
    return f" Note: this op carries {carried} — move that text to {destination}."


def shape_error(action: str, op: Mapping[str, Any]) -> str | None:
    """The argument-shape refusal of one op, decided before any op of its batch runs."""
    for key, none_only, message in _REQUIRED.get(action, ()):
        if (op.get(key) is None) if none_only else not op.get(key):
            return message + _misplaced(action, op)
    if action == "patch":
        if op.get("content") and (op.get("old_string") or op.get("new_string") is not None):
            return edit.EITHER_OR
        if not op.get("old_string") and not op.get("content"):
            return edit.NEEDS_OLD + _misplaced(action, op)
        if not op.get("content") and op.get("new_string") is None:
            return edit.NEEDS_NEW
    return None


def _target(op: Mapping[str, Any]) -> str:
    rewrite = op["action"] == "patch" and bool(op.get("content"))
    path = str(op.get("file_path") or "").strip()
    return "SKILL.md" if op["action"] == "create" or rewrite or not path else posixpath.normpath(path.lstrip("/"))


def validate(ops: Sequence[Any], default_name: str | None,
             locked: Callable[[str, str], str | None]) -> list[str] | str:
    """Each op's skill name, or the refusal of the first bad op (no effect has happened yet)."""
    names: list[str] = []
    for i, op in enumerate(ops):
        if not isinstance(op, dict) or not op.get("action"):
            return f"operations[{i}] needs an 'action'."
        action = op["action"]
        if action not in BATCHABLE:
            return (f"operations[{i}]: unknown action '{action}'. Batchable: {', '.join(BATCHABLE)}; "
                    "delete must be sole.")
        name = op.get("name") or default_name
        if not name:
            return f"operations[{i}] needs a 'name' (the skill it targets)."
        if (err := shape_error(action, op)) is not None:
            return f"operations[{i}] ({action} on '{name}'): {err}"
        if action == "create" and (err := edit.category_error(op.get("category"))) is not None:
            return f"operations[{i}] ({action} on '{name}'): {err}"
        names.append(name)
        if action == "create" and name in names[:-1]:
            return f"operations[{i}]: create for '{name}' must precede that skill's other ops."
        if (refusal := locked(name, action)) is not None:
            return refusal
    touched: set[tuple[str, str]] = set()
    for i, op in enumerate(ops):
        key = (names[i], _target(op))
        destructive = op["action"] in ("create", "write_file", "remove_file") or (
            op["action"] == "patch" and bool(op.get("content")))
        if destructive and key in touched:
            return (f"operations[{i}]: {op['action']} on '{key[1]}' of skill '{key[0]}' — an earlier op in this batch "
                    "already touched that file, and this op would silently discard its work. One destructive op "
                    "(write_file/remove_file/full rewrite) per file per batch; put it first, or fold the change in. "
                    "Patch chains are fine.")
        touched.add(key)
    return names


@dataclass(frozen=True, slots=True)
class _Saved:
    before: Path | None            # the skill directory before the batch (None: the batch creates it)
    copy: Path | None              # its copy
    adopted: bool                  # an empty directory the batch's create reuses
    linked: tuple[Path, bytes] | None   # SKILL.md's target and bytes when it links outside the skill


def _linked_bytes(skill_dir: Path) -> tuple[Path, bytes] | None:
    link = skill_dir / "SKILL.md"
    real = Path(os.path.realpath(link))
    if link.is_symlink() and real.is_file() and not real.is_relative_to(os.path.realpath(skill_dir)):
        return real, real.read_bytes()
    return None


def snapshot(names: Sequence[str], skills: edit.Skills, into: Path, creates: Mapping[str, Path]) -> dict[str, _Saved]:
    saved: dict[str, _Saved] = {}
    for name in dict.fromkeys(names):
        before = skills.find(name)
        copy = into / name if before is not None and before.is_dir() else None
        if copy is not None and before is not None:
            try:
                shutil.copytree(before, copy, symlinks=True)
            except OSError as exc:
                raise OSError(f"Could not snapshot '{name}' for atomic batch: {exc}") from exc
        target = creates.get(name) if before is None else None
        saved[name] = _Saved(before, copy, target is not None and target.is_dir(),
                             _linked_bytes(before) if before is not None and copy is not None else None)
    return saved


def _restore(saved: _Saved, now: Path | None, written: Sequence[str]) -> None:
    if saved.copy is None or saved.before is None:
        if now is None or not now.is_dir():
            return
        if not saved.adopted:
            shutil.rmtree(now)
            return
        for rel in ("SKILL.md", *written):          # an adopted directory keeps whatever else landed in it
            (now / rel).unlink(missing_ok=True)
            for parent in (now / rel).parents:
                if parent == now or not parent.is_relative_to(now):
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break
        with contextlib.suppress(OSError):
            now.rmdir()
        return
    if now is None or not now.is_dir():
        shutil.copytree(saved.copy, saved.before, symlinks=True)
        return
    place, origin = (now.resolve(), saved.before.resolve()) if now.is_symlink() else (now, saved.before)
    holder = Path(tempfile.mkdtemp(prefix=f".{place.name}.rollback-", dir=place.parent))
    place.rename(holder / place.name)
    try:
        shutil.copytree(saved.copy, origin, symlinks=True)
    except BaseException:
        shutil.rmtree(origin, ignore_errors=True)
        (holder / place.name).rename(origin)
        holder.rmdir()
        raise
    shutil.rmtree(holder, ignore_errors=True)


def rollback(saved: Mapping[str, _Saved], skills: edit.Skills,
             applied: Sequence[Mapping[str, Any]]) -> tuple[str, bool]:
    notes = []
    for name, entry in saved.items():
        written = [posixpath.normpath(str(r["file_path"]).lstrip("/")) for r in applied
                   if r["name"] == name and r["action"] == "write_file" and r["file_path"]]
        try:
            _restore(entry, skills.find(name), written)
            rewrote = any(r["name"] == name and r["action"] == "patch" and not r.get("file_path") for r in applied)
            if entry.linked is not None and rewrote and (
                    not entry.linked[0].is_file() or entry.linked[0].read_bytes() != entry.linked[1]):
                atomic_write(entry.linked[0], entry.linked[1])
        except Exception as exc:  # each skill is restored on its own; a failure keeps its copy for the user
            notes.append(f"ROLLBACK FAILED for '{name}' ({exc})"
                         + (f"; snapshot preserved at '{entry.copy}'" if entry.copy is not None else ""))
    return ("; ".join(notes) if notes else "all touched skills rolled back"), bool(notes)


def run(ops: Sequence[Mapping[str, Any]], names: Sequence[str], skills: edit.Skills, scratch: str | None,
        one: Callable[[dict[str, Any]], str]) -> str:
    """Apply *ops* in order through *one* (the single-op path, gate already cleared)."""
    creates = {names[i]: (skills.settings.create_dir or skills.local) / str(op.get("category") or "").strip() / names[i]
               for i, op in enumerate(ops) if op.get("action") == "create"}
    into = Path(tempfile.mkdtemp(prefix="skill_batch_", dir=scratch))
    keep = False
    try:
        try:
            saved = snapshot(names, skills, into, creates)
        except OSError as exc:
            return json.dumps({"error": str(exc), "success": False},
                              ensure_ascii=False)
        applied: list[dict[str, Any]] = []
        for i, op in enumerate(ops):
            raw = one({**op, "name": names[i]})
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = {"success": False, "error": "unparseable op result"}
            if not parsed.get("success"):
                note, keep = rollback(saved, skills, applied)
                fail = {"success": False, "error": f"operations[{i}] ({op['action']} on '{names[i]}') failed: "
                                                   f"{parsed.get('error', 'unknown error')} — batch aborted, {note}.",
                        "failed_index": i, "completed_before_failure": i}
                for k, v in parsed.items():
                    if k not in ("success", "error") and v is not None:
                        fail.setdefault(k, v)
                return json.dumps(fail, ensure_ascii=False)
            row = {"name": names[i], "action": op["action"], "file_path": op.get("file_path"), "success": True}
            row.update({k: parsed[k] for k in _ADVISORY if parsed.get(k) is not None})
            applied.append(row)
        return json.dumps({"success": True, "operations_applied": len(applied), "results": applied},
                          ensure_ascii=False)
    finally:
        if not keep:
            shutil.rmtree(into, ignore_errors=True)
