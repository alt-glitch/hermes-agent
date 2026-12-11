"""Live transcripts: one append-only log per child under `cache/delegation/live/<id>/task-<n>.log`
and a `manifest.json` beside them, written as the child works so a person can `tail -f` it.

Best effort: a failed write turns that log off and never reaches the agent. Every line is
credential-redacted (forced: the cache directory is mounted into remote backends). Directories
older than seven days are pruned when a new delegation starts.
"""
from __future__ import annotations

import contextlib
import json
import shutil
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hermes.agent.delegation._texts import text
from hermes.agent.delegation.tasks import Task
from hermes.agent.events import Event, MessageStarted, ToolFinished, ToolStarted, TurnEnded
from hermes.core.redact import Mode, Redactor
from hermes.model import TextDelta

_RETENTION = 7 * 86400
_ASSISTANT, _ARGS, _RESULT, _KICKOFF = 600, 220, 400, 500
_STAMP = "%Y-%m-%d %H:%M:%S"
_PRIMARY = ("command", "path", "query", "url", "goal", "pattern", "name", "code")


def _one_line(value: Any, limit: int) -> str:
    flat = " ".join(str(value or "").split())
    return flat[:limit] + f" …(+{len(flat) - limit} chars)" if len(flat) > limit else flat


def _redact(line: str) -> str:
    return str(Redactor().redact(line, Mode(force=True))) if line else line


def _preview(arguments: str) -> str:
    """What `main` shows inside `-> tool(...)`: the call's primary argument, else its JSON."""
    try:
        args = json.loads(arguments or "{}")
    except ValueError:
        return arguments
    if isinstance(args, dict):
        for key in _PRIMARY:
            if isinstance(args.get(key), str):
                return args[key]
    return arguments


class TaskLog:
    """The live transcript of one task. `observe` takes the child's events in order."""

    def __init__(self, path: Path, delegation_id: str, task: Task) -> None:
        self.path: Path | None = path
        self._lock = threading.Lock()
        self._reply: list[str] = []
        self._tools: dict[str, tuple[str, float]] = {}
        goal = _one_line(task.goal, _KICKOFF)
        try:
            path.write_text(text("live", "header").format(id=delegation_id, index=task.index, goal=_redact(goal),
                                                          started=time.strftime(_STAMP)), encoding="utf-8")
        except OSError:
            self.path = None
        context = f" | context: {_one_line(task.context, _KICKOFF)}" if task.context else ""
        self.line("user", f"kickoff: {goal}{context}")

    def line(self, role: str, body: str) -> None:
        if self.path is None:
            return
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} {role:<9}| {_redact(body)}\n")
        except OSError:
            self.path = None

    def observe(self, event: Event) -> None:
        match event:
            case TextDelta(delta):
                self._reply.append(delta)
            case MessageStarted() | TurnEnded():
                self._flush()
            case ToolStarted(call):
                self._flush()
                self._tools[call.id] = (call.name, time.monotonic())
                self.line("tool", f"-> {call.name}({_one_line(_preview(call.arguments), _ARGS)})")
            case ToolFinished(call, status, content):
                name, started = self._tools.pop(call.id, (call.name, time.monotonic()))
                ok = "ok" if status.value == "ok" else "ERROR"
                self.line("result", f"{name} {ok} {time.monotonic() - started:.1f}s: {_one_line(content, _RESULT)}")
            case _:
                pass

    def _flush(self) -> None:
        reply, self._reply = "".join(self._reply).strip(), []
        if reply:
            self.line("think", _one_line(reply, 300))
            self.line("assistant", _one_line(reply, _ASSISTANT))

    def completed(self, entry: Mapping[str, Any]) -> None:
        """The child's run ended (`main`'s `subagent.complete` line)."""
        summary = entry.get("summary")
        parts = [f"status={entry.get('status', '?')}", f"duration={entry.get('duration_seconds')}s",
                 f"summary: {_one_line(summary, _RESULT)}" if summary else ""]
        self.line("final", _one_line(" ".join(p for p in parts if p), _ASSISTANT))

    def finalize(self, entry: Mapping[str, Any]) -> None:
        exit_reason = entry.get("exit_reason")
        parts = [f"end status={entry.get('status', '?')}", f"exit_reason={exit_reason}" if exit_reason else "",
                 "(iteration budget exhausted)" if exit_reason == "max_iterations" else "",
                 f"error: {_one_line(entry['error'], _RESULT)}" if entry.get("error") else ""]
        self.line("final", _one_line(" ".join(p for p in parts if p), _ASSISTANT))


class LiveLogs:
    """The transcripts and manifest of one delegation."""

    def __init__(self, cache: Path, delegation_id: str, tasks: Sequence[Task], model: str | None) -> None:
        self.root = cache / "live"
        self.id = delegation_id
        self._lock = threading.Lock()
        _prune(self.root)
        directory = self.root / delegation_id
        with contextlib.suppress(OSError):
            directory.mkdir(parents=True, exist_ok=True)
        self.logs = [TaskLog(directory / f"task-{t.index}.log", delegation_id, t) for t in tasks]
        self.manifest = directory / "manifest.json"
        self._write({"delegation_id": delegation_id, "started": time.strftime(_STAMP), "task_count": len(tasks),
                     "model": model, "provider": None,
                     "tasks": [{"index": t.index, "goal": _redact(t.goal[:500]), "log": self.path(t.index),
                                "status": "running"} for t in tasks]})

    def path(self, index: int) -> str | None:
        log = self.logs[index] if 0 <= index < len(self.logs) else None
        return str(log.path) if log is not None and log.path is not None else None

    def settle(self, entries: Sequence[Mapping[str, Any]]) -> None:
        """These tasks' end status into the manifest (the units of one call settle in turn)."""
        with self._lock:
            self._settle(entries)

    def _settle(self, entries: Sequence[Mapping[str, Any]]) -> None:
        try:
            manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        by_index = {e.get("task_index"): e for e in entries}
        for task in manifest.get("tasks", []):
            if (entry := by_index.get(task.get("index"))) is not None:
                task["status"] = entry.get("status", task.get("status"))
                for key in ("exit_reason", "model"):
                    if entry.get(key):
                        task[key] = entry[key]
        if not manifest.get("model"):
            manifest["model"] = next((t["model"] for t in manifest.get("tasks", []) if t.get("model")), None)
        manifest["completed"] = time.strftime(_STAMP)
        self._write(manifest)

    def _write(self, manifest: Mapping[str, Any]) -> None:
        with contextlib.suppress(OSError):
            self.manifest.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


def _prune(root: Path) -> None:
    cutoff = time.time() - _RETENTION
    try:
        stale = [d for d in root.iterdir() if d.is_dir() and d.stat().st_mtime < cutoff]
    except OSError:
        return
    for directory in stale:
        shutil.rmtree(directory, ignore_errors=True)
