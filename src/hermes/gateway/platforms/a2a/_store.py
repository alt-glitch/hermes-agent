"""What the A2A server keeps: tasks (in memory, the last 500 finished ones still answer `GetTask`),
turns per conversation (the anti-loop cap), requests per peer (the rate limit), and two files in the
profile's home that `main` wrote and its `a2a_history` tool reads: `a2a_conversations/<context>.jsonl`
(one message per line, after an owner line for a context a named peer opened) and `a2a_audit.jsonl`.
Request threads and the gateway's loop both use these, so each holds a lock.
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import uuid
from collections import OrderedDict, defaultdict, deque
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from pathlib import Path

from hermes.gateway.platforms.a2a import _wire as wire

KEEP_FINISHED = 500
TURN_TTL = 3600.0


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    context: str
    peer: str
    owner: str
    state: str = wire.SUBMITTED
    reply: str = ""
    created: float = field(default_factory=time.time)
    created_iso: str = field(default_factory=wire.now_iso)
    push_url: str = ""
    push_id: str = ""

    def wire(self, *, artifacts: bool = True) -> dict[str, object]:
        return wire.task(self.id, self.context, self.state, self.reply, artifacts=artifacts)

    def push_view(self) -> dict[str, object]:
        return {"configId": self.push_id, "taskId": self.id, "createdAt": self.created_iso,
                "pushNotificationConfig": {"url": self.push_url}}


class Tasks:
    """Every task by id; a reader sees only the tasks its owner created."""

    def __init__(self) -> None:
        self._tasks: OrderedDict[str, Task] = OrderedDict()
        self._watchers: dict[str, list[Future[tuple[str, str]]]] = {}
        self._lock = threading.Lock()

    def add(self, task: Task) -> Task:
        with self._lock:
            self._tasks[task.id] = task
        return task

    def get(self, task_id: str, owner: str) -> Task | None:
        with self._lock:
            found = self._tasks.get(task_id)
        return found if found is not None and found.owner == owner else None

    def update(self, task_id: str, **changes: object) -> Task | None:
        with self._lock:
            found = self._tasks.get(task_id)
            if found is None:
                return None
            self._tasks[task_id] = replace(found, **changes)  # type: ignore[arg-type]
            return self._tasks[task_id]

    def working(self, task_id: str) -> None:
        with self._lock:
            found = self._tasks.get(task_id)
            if found is not None and found.state not in wire.TERMINAL:
                self._tasks[task_id] = replace(found, state=wire.WORKING)

    def finish(self, task_id: str, state: str, reply: str = "") -> Task | None:
        """The task's terminal state, once (a second finish is ignored and returns None)."""
        with self._lock:
            found = self._tasks.get(task_id)
            if found is None or found.state in wire.TERMINAL:
                return None
            done = self._tasks[task_id] = replace(found, state=state, reply=reply)
            watchers = self._watchers.pop(task_id, [])
            finished = [t for t, task in self._tasks.items() if task.state in wire.TERMINAL]
            for old in finished[: max(0, len(finished) - KEEP_FINISHED)]:
                self._tasks.pop(old, None)
        for watcher in watchers:
            if not watcher.done():
                watcher.set_result((state, reply))
        return done

    def watch(self, task_id: str, owner: str) -> Future[tuple[str, str]] | None:
        with self._lock:
            found = self._tasks.get(task_id)
            if found is None or found.owner != owner:
                return None
            watcher: Future[tuple[str, str]] = Future()
            if found.state in wire.TERMINAL:
                watcher.set_result((found.state, found.reply))
            else:
                self._watchers.setdefault(task_id, []).append(watcher)
            return watcher

    def page(self, owner: str, context: str, state: str, size: int, offset: int) -> tuple[list[Task], int, int]:
        size = max(1, min(size or 50, 100))
        with self._lock:
            found = [t for t in reversed(self._tasks.values()) if t.owner == owner
                     and (not context or t.context == context) and (not state or t.state == state)]
        following = offset + size if offset + size < len(found) else 0
        return found[offset:offset + size], following, len(found)

    def set_push(self, task_id: str, owner: str, url: str) -> Task | None:
        if self.get(task_id, owner) is None:
            return None
        return self.update(task_id, push_url=url, push_id="cfg-" + uuid.uuid4().hex[:12])

    def take_push(self, task_id: str) -> str:
        with self._lock:
            found = self._tasks.get(task_id)
            if found is None:
                return ""
            self._tasks[task_id] = replace(found, push_url="")
            return found.push_url

    def stale(self, older_than: float, busy: set[str]) -> list[str]:
        with self._lock:
            return [t.id for t in self._tasks.values() if t.id not in busy and t.state not in wire.TERMINAL
                    and time.time() - t.created > older_than]


class Turns:
    """Inbound turns per conversation (an hour of quiet forgets one)."""

    def __init__(self) -> None:
        self._turns: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def count(self, context: str) -> int:
        with self._lock:
            now = time.time()
            self._turns = {c: v for c, v in self._turns.items() if now - v[1] <= TURN_TTL}
            turns = self._turns.get(context, (0, now))[0] + 1
            self._turns[context] = (turns, now)
            return turns

    def reset(self, context: str) -> None:
        with self._lock:
            self._turns.pop(context, None)


class Limiter:
    """A sliding one-minute window of requests per peer."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = max(1, per_minute)
        self._seen: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, peer: str) -> bool:
        with self._lock:
            now, seen = time.time(), self._seen[peer]
            while seen and now - seen[0] > 60.0:
                seen.popleft()
            if len(seen) >= self.per_minute:
                return False
            seen.append(now)
            return True


@dataclass(frozen=True, slots=True)
class Logs:
    """The profile's A2A files."""

    home: Path

    def conversation(self, context: str) -> Path:
        stem = "".join(c for c in (context or "default") if c.isalnum() or c in "-_") or "default"
        return self.home / "a2a_conversations" / f"{stem}.jsonl"

    def append(self, context: str, role: str, text: str, task_id: str) -> None:
        """One message of a conversation; never raises."""
        with contextlib.suppress(OSError):
            path = self.conversation(context)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps({"ts": time.time(), "role": role, "text": text, "task_id": task_id},
                                     ensure_ascii=False) + "\n")

    def owner(self, context: str) -> str | None:
        """The owner stamped on a conversation, None when it has none; `ValueError` when its log
        cannot be trusted (an owner line that does not parse, or names another conversation)."""
        try:
            handle = self.conversation(context).open("rb")
        except FileNotFoundError:
            return None
        with handle:
            for raw in handle:
                line = raw.decode("utf-8-sig")
                try:
                    entry = json.loads(line)
                except ValueError:
                    if line.startswith('{"owner": '):
                        raise ValueError(f"the owner line of {context!r} does not parse") from None
                    continue
                if not isinstance(entry, dict) or "owner" not in entry:
                    continue
                if not isinstance(entry["owner"], str) or entry.get("context_id") != context:
                    raise ValueError(f"the conversation log of {context!r} belongs to another conversation")
                return entry["owner"]
        return None

    def stamp(self, context: str, owner: str) -> None:
        """Record *owner* as the conversation's, synced (admission waits for it; `OSError` refuses)."""
        path = self.conversation(context)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps({"owner": owner, "context_id": context, "ts": time.time()}, ensure_ascii=False)
                + "\n").encode()
        with path.open("a+b") as out:
            if out.seek(0, os.SEEK_END):
                out.seek(-1, os.SEEK_END)
                if out.read(1) != b"\n":
                    line = b"\n" + line
            out.write(line)
            out.flush()
            os.fsync(out.fileno())

    def audit(self, direction: str, peer: str, task_id: str, summary: str) -> None:
        with contextlib.suppress(OSError):
            self.home.mkdir(parents=True, exist_ok=True)
            with (self.home / "a2a_audit.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps({"ts": time.time(), "direction": direction, "peer": peer, "task_id": task_id,
                                      "summary": (summary or "")[:500]}, ensure_ascii=False) + "\n")
