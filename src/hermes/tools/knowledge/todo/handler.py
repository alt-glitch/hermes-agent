"""The `todo_list` tool and the list it edits.

The list belongs to the conversation (`ConversationState.extra`), never to the process: two
conversations in one gateway each have their own. List position is priority; `parent` nests a
subtask under another item. Every write that changes the list bumps `revision`, which a client
uses to drop stale updates and a resumed session uses to pick the newest snapshot.
"""

import enum
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ConversationState, ToolContext

# The list is re-read into the context after every compaction, so neither the item count nor
# one item's text may grow without bound (that would defeat the compaction it rides through).
MAX_ITEMS = 256
MAX_CONTENT_CHARS = 4000
_TRUNCATED = "… [truncated]"
# The compactor recognizes the re-inserted row by this header.
INJECTION_HEADER = "[Your active task list was preserved across context compression]"
_STATE_KEY = "todo_list"


class Status(enum.StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


_MARKERS = {Status.COMPLETED: "[x]", Status.IN_PROGRESS: "[>]", Status.PENDING: "[ ]", Status.CANCELLED: "[~]"}
_ACTIVE = (Status.PENDING, Status.IN_PROGRESS)


class InvalidTodo(ValueError):
    """An item the model sent cannot be stored; the whole write is refused."""


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    content: str
    status: Status
    parent: str | None = None

    def to_json(self) -> dict[str, str]:
        row = {"id": self.id, "content": self.content, "status": self.status.value}
        return row if self.parent is None else {**row, "parent": self.parent}


@dataclass(slots=True)
class TodoBoard:
    items: tuple[Item, ...] = ()
    revision: int = 0

    def write(self, todos: Sequence[Any], *, merge: bool) -> int:
        """Replace the list, or update by id and append new items; returns how many items the list asked for (past
        `MAX_ITEMS` the rest are dropped). Raises `InvalidTodo` and leaves the list as it was."""
        fresh = _merged(self.items, todos) if merge else _lift_active([_parse(t) for t in _last_per_id(todos)])
        settled = _settle(fresh)
        if settled != self.items:
            self.items = settled
            self.revision += 1
        return len(fresh)

    def restore(self, todos: Sequence[Any], revision: Any = 0) -> None:
        """Adopt a snapshot (a resumed session's newest todo result) without minting a revision."""
        self.items = _settle(_lift_active([_parse(t) for t in _last_per_id(todos)]))
        try:
            self.revision = max(0, int(revision or 0))
        except (TypeError, ValueError):
            self.revision = 0

    def injection_text(self) -> str | None:
        """The list as re-inserted after a compaction, or None when nothing is active. Finished
        items are left out (the model would redo them); a finished parent stays when a descendant
        is active, so the subtask keeps its context."""
        children: dict[str, list[Item]] = {}
        for item in self.items:
            if item.parent:
                children.setdefault(item.parent, []).append(item)

        def render(item: Item, depth: int, out: list[str]) -> bool:
            below: list[str] = []
            active_below = False
            for child in children.get(item.id, []):
                active_below |= render(child, depth + 1, below)
            keep = item.status in _ACTIVE or active_below
            if keep:
                out.append(f"{'  ' * depth}- {_MARKERS[item.status]} {item.id}. {item.content} ({item.status.value})")
                out.extend(below)
            return keep

        lines = [INJECTION_HEADER]
        for item in self.items:
            if not item.parent:
                render(item, 0, lines)
        return "\n".join(lines) if len(lines) > 1 else None


_NAMES = frozenset({"todo_list", "todo"})
_MAX_RESULT_CHARS = 512_000            # a larger row is not a todo result the tool could have written


def restore_from(rows: Sequence[Mapping[str, Any]], state: ConversationState) -> bool:
    """A resumed conversation's list: the newest todo result in *rows* whose call is in the reply
    right before it (a forged bare tool row must not seed the list). True when one was adopted."""
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        content = row.get("content")
        if row.get("role") != "tool" or not isinstance(content, str) or len(content) > _MAX_RESULT_CHARS:
            continue
        if '"todos"' not in content or not _answers_todo_call(rows, index):
            continue
        try:
            data = json.loads(content)
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("todos"), list):
            board(state).restore(data["todos"], data.get("revision", 1))
            return True
    return False


def _answers_todo_call(rows: Sequence[Mapping[str, Any]], index: int) -> bool:
    call_id = rows[index].get("tool_call_id")
    for prior in reversed(rows[:index]):
        if prior.get("role") == "assistant":
            return any(c.get("id") == call_id and _is_todo_call(c.get("function") or {})
                       for c in prior.get("tool_calls") or () if isinstance(c, Mapping))
        if prior.get("role") != "tool":
            return False
    return False


def _is_todo_call(function: Mapping[str, Any]) -> bool:
    """A todo call by name, or through the tool_call bridge wrapping exactly that one call."""
    if function.get("name") in _NAMES:
        return True
    if function.get("name") != "tool_call":
        return False
    try:
        calls = json.loads(function.get("arguments") or "{}").get("calls")
    except (ValueError, AttributeError):
        return False
    return isinstance(calls, list) and len(calls) == 1 and isinstance(calls[0], dict) and calls[0].get("name") in _NAMES


def board(state: ConversationState) -> TodoBoard:
    found = state.extra.get(_STATE_KEY)
    if not isinstance(found, TodoBoard):
        found = state.extra[_STATE_KEY] = TodoBoard()
    return found


def todo_list(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """Write `todos` (replace, or `merge` by id), or read when absent; always the full list."""
    todos, current = args.get("todos"), board(ctx.state)
    if todos is not None:
        if not isinstance(todos, list):
            return tool_error(f"todos must be a list, got {type(todos).__name__}")
        try:
            asked = current.write(todos, merge=bool(args.get("merge", False)))
        except InvalidTodo as e:
            return tool_error(str(e))
    else:
        asked = len(current.items)
    rows = [item.to_json() for item in current.items]
    summary = {"total": len(rows)} | {s.value: sum(1 for i in current.items if i.status is s) for s in Status}
    out: dict[str, object] = {"todos": rows, "revision": current.revision, "summary": summary}
    if asked > MAX_ITEMS:   # harness item 6: `main` drops the rest without a word
        out["dropped"] = (f"The list holds at most {MAX_ITEMS} items: kept the first {MAX_ITEMS} of {asked}, "
                          f"dropped {asked - MAX_ITEMS}. Finish or remove items before adding more.")
    return json.dumps(out, ensure_ascii=False)


# --- parsing and list rules ----------------------------------------------------------------------


def _text(value: Any) -> str:
    return str(value).strip()


def _cap(content: str) -> str:
    """Keep the head: it is the actionable part."""
    return content if len(content) <= MAX_CONTENT_CHARS else content[:MAX_CONTENT_CHARS - len(_TRUNCATED)] + _TRUNCATED


def _status(value: Any) -> Status | None:
    try:
        return Status(_text(value).lower())
    except ValueError:
        return None


def _parse(raw: Any) -> Item:
    """One item; a missing id reads as `?` and an unknown status as pending. Empty content refuses
    the write: an item with no text is a model mistake worth naming."""
    if not isinstance(raw, dict):
        return Item("?", "(invalid item)", Status.PENDING)
    item_id = _text(raw.get("id", "")) or "?"
    content = _text(raw.get("content", ""))
    if not content:
        raise InvalidTodo(f"Todo item '{item_id}' has empty or missing content. "
                          "Each item must have a non-empty description.")
    parent = _text(raw.get("parent") or "")
    return Item(item_id, _cap(content), _status(raw.get("status", "pending")) or Status.PENDING,
                parent if parent and parent != item_id else None)


def _last_per_id(todos: Sequence[Any]) -> list[Any]:
    """A repeated id keeps its last occurrence, at that occurrence's position."""
    last: dict[str, int] = {}
    for i, raw in enumerate(todos):
        key = _text(raw.get("id", "")) if isinstance(raw, dict) else f"__invalid_{i}"
        last[key or "?"] = i
    return [todos[i] for i in sorted(last.values())]


def _merged(items: tuple[Item, ...], todos: Sequence[Any]) -> list[Item]:
    """Update existing items in the fields given; append unknown ids. An item without an id (or
    not an object) cannot be matched and is skipped."""
    by_id = {item.id: item for item in items}
    order = list(items)
    for raw in _last_per_id(todos):
        if not isinstance(raw, dict) or not (item_id := _text(raw.get("id", ""))):
            continue
        current = by_id.get(item_id)
        if current is None:
            by_id[item_id] = new = _parse(raw)
            order.append(new)
            continue
        content = _cap(_text(raw["content"])) if raw.get("content") else current.content
        status = (_status(raw["status"]) if raw.get("status") else None) or current.status
        parent = (_text(raw["parent"] or "") or None) if "parent" in raw else current.parent
        by_id[item_id] = Item(item_id, content, status, parent)
    return _lift_active(list({item.id: by_id[item.id] for item in order}.values()))


def _lift_active(items: list[Item]) -> list[Item]:
    """Move the in-progress step ahead of any pending placeholder written before it. A nested list
    keeps its authored order: moving one item would tear a subtask from its siblings."""
    statuses = [item.status for item in items]
    if any(item.parent for item in items) or Status.IN_PROGRESS not in statuses:
        return items
    active = statuses.index(Status.IN_PROGRESS)
    if Status.PENDING not in statuses[:active]:
        return items
    lifted = items.copy()
    lifted.insert(statuses.index(Status.PENDING), lifted.pop(active))
    return lifted


def _settle(items: list[Item]) -> tuple[Item, ...]:
    """Keep the priority head, then drop dangling parents and cut cycles (an item in a cycle would
    never render: no root reaches it)."""
    items = items[:MAX_ITEMS]
    last = {item.id: i for i, item in enumerate(items)}
    parents = [item.parent if item.parent in last else None for item in items]
    for start, item in enumerate(items):
        walked, node = {item.id: start}, start
        while (parent := parents[node]) is not None:
            if parent in walked:
                # Cut where this walk re-enters itself: the start may hang below the cycle and
                # keeps its own link.
                parents[walked[parent]] = None
                break
            node = last[parent]
            walked[parent] = node
    return tuple(item if item.parent == parent else Item(item.id, item.content, item.status, parent)
                 for item, parent in zip(items, parents, strict=True))
