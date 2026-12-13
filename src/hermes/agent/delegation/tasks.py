"""The `delegate_task` arguments parsed once into `Task`s, or the refusal text the model is shown.

The checks and their wording are `main`'s: a JSON-array string is recovered, the per-call task cap
refuses the whole call, placeholder and template goals are refused in a fan-out, and a malformed
`output_schema` or `images` list refuses the call before any child exists.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes_plugin.delegation import RESERVED_TASK_PARAMETERS

from hermes.agent.delegation import schema
from hermes.agent.delegation.texts import text

_PLACEHOLDER = re.compile(r"^(todo|task\s*\d+)$", re.IGNORECASE)
_TEMPLATE = re.compile(r"<[A-Za-z][A-Za-z0-9]*(?:[ _-][A-Za-z0-9]+)+>|\{[A-Za-z][A-Za-z0-9]*(?:[ _-][A-Za-z0-9]+)+\}")
_MIN_FANOUT_GOAL = 10
_MAX_IMAGES = 8


@dataclass(frozen=True, slots=True)
class Task:
    index: int
    goal: str
    context: str | None = None
    schema: Mapping[str, Any] | None = None
    images: tuple[str, ...] = ()
    group: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)  # the session's delegation backend's own fields


class Refused(Exception):
    """The call is refused as a whole; the message is the model-facing error."""


def parse(args: Mapping[str, Any], max_children: int) -> tuple[Task, ...]:
    """Raises `Refused`. A legacy top-level `goal` (with `context`, `output_schema`, `images`) is one task."""
    raw, fanout = _task_list(args, max_children)
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise Refused(text("errors", "not_object").format(i=i, kind=type(item).__name__))
        if not str(item.get("goal") or "").strip():
            raise Refused(text("errors", "missing_goal").format(i=i))
    if fanout:
        _fanout_gate(raw)
    single = len(raw) == 1
    tasks = []
    for i, item in enumerate(raw):
        raw_schema = item.get("output_schema")
        if raw_schema is None and single:
            raw_schema = args.get("output_schema")
        coerced, error = schema.coerce(raw_schema)
        if error:
            raise Refused(text("errors", "schema_invalid").format(i=i, error=error))
        images = item.get("images")
        if images is None and single:
            images = args.get("images")
        context = item.get("context")
        group = item.get("group")
        params = {k: v for k, v in item.items() if k not in RESERVED_TASK_PARAMETERS}
        tasks.append(Task(i, str(item["goal"]), str(context) if context else None, coerced, _images(images, i),
                          str(group) if group not in (None, "") else None, params))
    return tuple(tasks)


def _task_list(args: Mapping[str, Any], max_children: int) -> tuple[list[Any], bool]:
    """The raw task objects, and whether they came as a `tasks` array (the fan-out gate applies)."""
    tasks = args.get("tasks")
    if isinstance(tasks, str):
        stripped = tasks.strip()
        if not stripped:
            raise Refused(text("errors", "empty_tasks_string"))
        try:
            tasks = json.loads(stripped)
        except json.JSONDecodeError as error:
            raise Refused(text("errors", "tasks_bad_json").format(error=error.msg)) from None
        if not isinstance(tasks, list):
            raise Refused(text("errors", "tasks_not_list").format(kind=type(tasks).__name__))
    if isinstance(tasks, list) and tasks:
        if len(tasks) > max_children:
            raise Refused(text("errors", "too_many").format(n=len(tasks), max=max_children))
        return tasks, True
    goal = args.get("goal")
    if isinstance(goal, str) and goal.strip():
        return [{"goal": goal, "context": args.get("context")}], False
    raise Refused(text("errors", "no_tasks"))


def _fanout_gate(tasks: list[dict[str, Any]]) -> None:
    for i, item in enumerate(tasks):
        goal = str(item.get("goal", "")).strip()
        if _PLACEHOLDER.match(" ".join(goal.lower().split())):
            raise Refused(text("errors", "placeholder").format(i=i, goal=repr(goal)))
        if marker := _TEMPLATE.search(goal):
            raise Refused(text("errors", "template_marker").format(i=i, marker=repr(marker.group(0))))
        if len(goal) < _MIN_FANOUT_GOAL and len(tasks) >= 2:
            raise Refused(text("errors", "too_short").format(i=i, goal=repr(goal)))


def _images(raw: Any, i: int) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        raise Refused(text("errors", "images_not_list").format(i=i))
    if any(not isinstance(item, str) or not item.strip() for item in raw):
        raise Refused(text("errors", "images_bad_entry").format(i=i))
    if len(raw) > _MAX_IMAGES:
        raise Refused(text("errors", "images_too_many").format(i=i, n=len(raw)))
    return tuple(item.strip() for item in raw)
