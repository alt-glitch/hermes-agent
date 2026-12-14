"""Completed background commands in the profile's bounded, read-only result history.

The original receipt fields remain authoritative. New receipts also remember the time of
completion, launch settings and output counts. A receipt never carries a live process handle.
"""

import time
from collections.abc import Iterator, Set
from dataclasses import dataclass
from pathlib import Path

from hermes.core.background import TAIL_CHARS, Output, Process, StartedBy, Watch, from_receipt, proc_id
from hermes.core.ids import InvalidId, ToolCallId, tool_call_id
from hermes.core.json import as_int, as_str, as_strings, parse_object
from hermes.core.text import strip_ansi
from hermes.core.units import epoch_seconds

RESULT_KEEP_S = 7 * 24 * 3600
RESULT_KEEP_N = 64


@dataclass(frozen=True, slots=True)
class Receipt:
    process: Process
    text: str  # The retained output. Only its tail goes on the wire.


def made_by(call: str) -> ToolCallId | None:
    """The tool call a process names (None outside a call, or for an id it cannot carry)."""
    try:
        return tool_call_id(call) if call else None
    except InvalidId:
        return None


def tail_of(text: str, limit: int) -> tuple[str, int]:
    """The last *limit* characters and how many were cut before them."""
    return (text[-limit:], len(text) - limit) if len(text) > limit else (text, 0)


def _retained(home: Path, *, prune: bool) -> list[tuple[float, Path]]:
    """Only producers prune. A list request or a tool lookup must not change another session's data."""
    directory = home / "logs" / "process-results"
    if directory.is_symlink() or directory.parent.is_symlink():
        return []
    cutoff = time.time() - RESULT_KEEP_S
    candidates: list[tuple[float, Path]] = []
    for path in directory.glob("proc_*.json"):
        try:
            if not path.is_symlink() and path.is_file():
                proc_id(path.stem)
                candidates.append((path.stat().st_mtime, path))
        except (OSError, ValueError):
            continue
    candidates.sort(reverse=True)
    keep = []
    for modified, path in candidates:
        if modified >= cutoff and len(keep) < RESULT_KEEP_N:
            keep.append((modified, path))
        elif prune:
            path.unlink(missing_ok=True)
    return keep


def prune_results(home: Path) -> None:
    _retained(home, prune=True)


def _read(path: Path, modified: float, owners: Set[str]) -> Receipt | None:
    data = parse_object(path.read_bytes())
    parent = as_str(data.get("parent_session_id"))
    if not parent or parent not in owners or data.get("id") != path.stem or data.get("sandbox_key"):
        return None
    code = as_int(data.get("exit_code"))
    command, output = as_str(data.get("command")), as_str(data.get("output"))
    reason = as_str(data.get("completion_reason"))
    if code is None or command is None or output is None or reason not in ("lost", "exited", "killed"):
        return None
    started = epoch_seconds(data["started_at"])
    finished = epoch_seconds(data.get("exited_at", modified))
    state = from_receipt(code, reason, as_str(data.get("termination_source")) or "", finished)
    text = strip_ansi(output)
    tail, cut = tail_of(text, TAIL_CHARS)
    kept = as_int(data.get("output_kept", len(text)))
    seen = as_int(data.get("output_seen", len(text)))
    if kept is None or seen is None or not 0 <= kept <= seen:
        return None
    process = Process(
        id=proc_id(path.stem), command=command, cwd=as_str(data.get("cwd")) or "",
        backend=as_str(data.get("backend")) or "unknown", pty=data.get("pty") is True,
        started_by=StartedBy(session=parent, turn=as_int(data.get("turn")) or 0,
                             call=made_by(as_str(data.get("tool_call_id")) or "")),
        started_at=started,
        notify=data.get("notify_on_complete") is True, heartbeat_s=as_int(data.get("heartbeat_seconds")) or 0,
        persist=data.get("persist_on_release") is True, state=state,
        output=Output(seen=seen, kept=kept, tail=tail, tail_cut=cut, truncated=seen > kept,
                      receipt=str(path), read=data.get("consumed") is True),
        watch=Watch(patterns=as_strings(data.get("watch_patterns")) or (), hits=as_int(data.get("watch_hits")) or 0,
                    off=as_str(data.get("watch_off"))),
        reattached_at=epoch_seconds(data["reattached_at"]) if data.get("reattached_at") is not None else None)
    return Receipt(process, text)


def receipts(home: Path, owners: Set[str], prefix: str = "") -> Iterator[Receipt]:
    """Owned receipts only. An unreadable entry cannot hide the other results."""
    if not owners:
        return
    for modified, path in _retained(home, prune=False):
        if path.stem.startswith(prefix):
            try:
                receipt = _read(path, modified, owners)
            except (OSError, ValueError, KeyError, OverflowError):
                continue
            if receipt is not None:
                yield receipt


def history(home: Path, owners: Set[str], live: tuple[Process, ...]) -> tuple[Process, ...]:
    """A live registry has the freshest values, including consumption after exit."""
    by_id = {r.process.id: r.process for r in receipts(home, owners)}
    by_id.update((p.id, p) for p in live)
    return tuple(sorted(by_id.values(), key=lambda process: process.started_at))
