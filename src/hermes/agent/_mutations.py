"""`main`'s file-mutation verifier (`agent/turn_explainers.py`): a `write_file` or `patch` that failed
this turn, and was not later superseded by a write that landed on the same file (nor changed on disk
since), is named under the turn's reply, so a model that claims an edit it did not make is caught.
The footer is shown, never stored or sent.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.tools import Status

MUTATING = frozenset({"write_file", "patch"})
_V4A_FILE = re.compile(r"^\*\*\*\s*(?:Update|Add|Delete)\s+File:\s*(.+)$", re.MULTILINE)
_V4A_MOVE = re.compile(r"^\*\*\*\s*Move\s+File:\s*(.+?)\s*->\s*(.+)$", re.MULTILINE)
# Bare absolute or home paths in the footer are backticked, so a chat platform never attaches them.
_BARE_PATH = re.compile(r"(?<![/:\w.`])(?:~/|/|[A-Za-z]:[/\\])(?:[\w.\-]+[/\\])*[\w.\-]+\.[\w]+")
_PREVIEW = 180
_SHOWN = 10
HEADER = ("⚠️ File-mutation verifier: {count} file edit(s) FAILED this turn despite any wording above that may "
          "suggest otherwise. Run `git status` or `read_file` to confirm what actually landed.")
ENTRY = "  • `{path}` — [{tool}] {preview}"
MORE = "  • … and {count} more"


@dataclass(frozen=True, slots=True)
class _Failure:
    tool: str
    preview: str
    identity: str
    stat: tuple[int, int] | None


@dataclass(slots=True)
class MutationLedger:
    """One turn's failed edits, keyed by the path as the model spelled it, first failure kept."""

    cwd: Path
    failed: dict[str, _Failure] = field(default_factory=dict)

    def record(self, tool: str, arguments: str, status: Status, content: str) -> None:
        if tool not in MUTATING:
            return
        args = _object(arguments)
        targets = _targets(tool, args)
        if not targets:
            return
        result = _object(content)
        landed = _landed(tool, result)
        if not landed and (status is not Status.OK or result.get("error") or result.get("success") is False):
            preview = _preview(content, result)
            for path in targets:
                identity = self._identity(path)
                self.failed.setdefault(path, _Failure(tool, preview, identity, _stat(identity)))
            return
        cleared = {self._identity(p) for p in (_landed_paths(result) or targets)} if landed else \
            {self._identity(p) for p in targets}
        self.failed = {p: f for p, f in self.failed.items() if f.identity not in cleared}

    def footer(self) -> str:
        """"" when nothing failed for good (an entry whose file changed since its failure is dropped:
        a terminal command may have made the edit)."""
        failed = [(p, f) for p, f in self.failed.items() if _stat(f.identity) == f.stat]
        if not failed:
            return ""
        lines = [HEADER.format(count=len(failed))]
        lines += [ENTRY.format(path=p, tool=f.tool, preview=f.preview or "failed") for p, f in failed[:_SHOWN]]
        if len(failed) > _SHOWN:
            lines.append(MORE.format(count=len(failed) - _SHOWN))
        return _BARE_PATH.sub(lambda m: f"`{m.group(0)}`", "\n".join(lines))

    def _identity(self, path: str) -> str:
        resolved = Path(os.path.expanduser(path))
        return os.path.normcase(os.path.normpath(resolved if resolved.is_absolute() else self.cwd / resolved))


def _object(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text.strip())
    except (ValueError, AttributeError):
        return {}
    return value if isinstance(value, dict) else {}


def _targets(tool: str, args: dict[str, Any]) -> list[str]:
    """`args["path"]` for a write or a find-and-replace, every file header of a V4A patch."""
    if tool == "write_file":
        return [str(args["path"])] if args.get("path") else []
    body = args.get("patch")
    v4a = isinstance(body, str) and bool(body.strip())
    replace = bool(args.get("path")) or bool(args.get("old_string"))
    if v4a and replace:
        mode = args.get("mode")
        v4a, replace = mode == "patch", mode == "replace"
    if replace and not v4a:
        return [str(args["path"])] if args.get("path") else []
    if not v4a:
        return []
    assert isinstance(body, str)
    paths = [m.group(1).strip() for m in _V4A_FILE.finditer(body)]
    for m in _V4A_MOVE.finditer(body):
        paths += [m.group(1).strip(), m.group(2).strip()]
    return [p for p in paths if p]


def _landed(tool: str, result: dict[str, Any]) -> bool:
    if not result or result.get("error"):
        return False
    return "bytes_written" in result if tool == "write_file" else result.get("success") is True


def _landed_paths(result: dict[str, Any]) -> list[str]:
    files = result.get("files_modified")
    landed = [str(p) for p in files if p] if isinstance(files, list) else []
    resolved = result.get("resolved_path")
    return landed or ([str(resolved)] if resolved else [])


def _preview(content: str, result: dict[str, Any]) -> str:
    text = result["error"] if isinstance(result.get("error"), str) else content
    text = " ".join(text.split())
    return text[:_PREVIEW - 1] + "…" if len(text) > _PREVIEW else text


def _stat(identity: str) -> tuple[int, int] | None:
    try:
        st = os.stat(identity)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size
