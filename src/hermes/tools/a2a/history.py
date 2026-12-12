"""Durable A2A conversations and audit, shared with the gateway across profile restarts."""

import contextlib
import json
import os
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from hermes.core.json import NotJson, as_str, parse_object
from hermes.tools.a2a.wire import A2ATaskId


@dataclass(frozen=True, slots=True)
class Logs:
    """The profile's A2A files."""

    home: Path

    def conversation(self, context: str) -> Path:
        stem = "".join(c for c in (context or "default") if c.isalnum() or c in "-_") or "default"
        return self.home / "a2a_conversations" / f"{stem}.jsonl"

    def append(self, context: str, role: str, text: str, task_id: A2ATaskId) -> None:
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

    def audit(self, direction: str, peer: str, task_id: A2ATaskId, summary: str) -> None:
        with contextlib.suppress(OSError):
            self.home.mkdir(parents=True, exist_ok=True)
            with (self.home / "a2a_audit.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps({"ts": time.time(), "direction": direction, "peer": peer, "task_id": task_id,
                                      "summary": (summary or "")[:500]}, ensure_ascii=False) + "\n")

    def contexts(self) -> list[str]:
        return sorted(p.stem for p in (self.home / "a2a_conversations").glob("*.jsonl") if not p.is_symlink())

    def tail(self, context: str, limit: int) -> list[tuple[str, str]]:
        """Only message rows count toward the limit. A corrupt row hides no earlier messages."""
        rows: deque[tuple[str, str]] = deque(maxlen=limit)
        path = self.conversation(context)
        if path.is_symlink():
            return []
        with contextlib.suppress(OSError), path.open("rb") as source:
            for raw in source:
                try:
                    item = parse_object(raw)
                except NotJson:
                    continue
                if (text := as_str(item.get("text"))) is not None and "owner" not in item:
                    rows.append((as_str(item.get("role")) or "?", text))
        return list(rows)
