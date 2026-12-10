"""One delegated child: a `Session` of its own, opened for one task and run for one turn (plus one
schema correction turn), whose ending becomes the task's result entry.

A child is opened on the parent's thread, in task order, and run on whatever thread the batch
gives it. Nobody can answer its questions (`ask` is None); it can be steered and stopped while it
runs; its row ends `agent_close`.
"""
from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent.delegation import entries, schema
from hermes.agent.delegation._texts import text
from hermes.agent.delegation.live import TaskLog
from hermes.agent.delegation.spec import ChildSpec
from hermes.agent.delegation.tasks import Task
from hermes.agent.events import EndReason, Event, TurnResult, UsageReported
from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.scalars import parse_bool
from hermes.model import Route
from hermes.tools import Provisioner

if TYPE_CHECKING:
    from hermes.agent.session import Session, SessionOptions

# What a child may never call (main's DELEGATE_BLOCKED_TOOLS, by toolset). An orchestrator keeps
# `delegation`. `manage_connections` goes after the build (`ChildSpec.dropped_tools`).
BLOCKED_TOOLSETS = ("delegation", "kanban", "clarify", "memory", "messaging", "cronjob", "desktop")
_UNLIMITED = 9223372036854775807
_IMAGE_URL = ("http://", "https://", "data:image/")


@dataclass(frozen=True, slots=True)
class Family:
    """What every child of one parent inherits."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    route: Route
    options: SessionOptions            # the parent's
    cwd: Path
    parent_id: str
    depth: int                         # the parent's depth (0: a conversation of the user's)
    packages: Provisioner


def section(config: Config) -> Mapping[str, Any]:
    value = config.get("delegation")
    return value if isinstance(value, dict) else {}


def knob(config: Config, key: str, default: int, floor: int = 1) -> int:
    value = section(config).get(key)
    try:
        return max(floor, int(value)) if value is not None else default
    except (TypeError, ValueError):
        return default


def max_iterations(config: Config) -> int | None:
    raw = section(config).get("max_iterations")
    try:
        value = int(raw) if raw is not None and str(raw).strip().lower() not in ("none", "unlimited", "") else None
    except (TypeError, ValueError):
        value = None
    return value if value and value > 0 else None


def is_orchestrator(family: Family) -> bool:
    enabled = parse_bool(section(family.config).get("orchestrator_enabled"), True)
    return enabled and family.depth + 1 < knob(family.config, "max_spawn_depth", 1)


def system_block(family: Family) -> str:
    """The child block every request of the child carries after its system prompt."""
    parts = [text("child_prompt", "head"), text("child_prompt", "workspace").format(path=family.cwd)]
    if files := _context_files(family):
        parts.append(text("child_prompt", "context_files_intro") + files.strip())
    parts.append(text("child_prompt", "completion"))
    if is_orchestrator(family):
        depth, cap = family.depth + 1, knob(family.config, "max_spawn_depth", 1)
        note = text("child_prompt", "leaf_children" if depth + 1 >= cap else "nested_children")
        parts.append(text("child_prompt", "orchestrator") + text("child_prompt", "depth_note").format(
            depth=depth, max=cap) + note)
    return "\n".join(parts)


def _context_files(family: Family) -> str:
    """The workspace's project files (SOUL.md is the parent's identity, never the child's)."""
    from hermes.agent.prompt import _context_files as context_files
    from hermes.agent.prompt.facts import Facts
    from hermes.agent.prompt.types import PromptInputs
    from hermes.core.clock import Instant

    inputs = PromptInputs(home=family.home, cwd=family.cwd, scratch=family.home.path / "cache" / "scratch",
                          config=family.config, environ=family.environ,
                          model=family.route.model, provider=family.route.provider, platform="subagent",
                          session_id=None, started=Instant(time.time()), tool_names=frozenset())
    facts = Facts.of(inputs, None, None, None, None, False, False, True)
    return context_files.render(facts)


def first_message(task: Task) -> str:
    """The brief: context (with the output contract) before the goal, image hints after it."""
    goal = task.goal
    if task.images:
        hints = [text("images", "path").format(path=p) for p in task.images
                 if not p.startswith(_IMAGE_URL) and os.path.isfile(p)]
        hints += [text("images", "url").format(url=u) for u in task.images if u.startswith(("http://", "https://"))]
        if hints:
            goal = goal + "\n\n" + "\n".join(hints) + text("images", "tail")
    context = schema.with_contract(task.context, task.schema) if task.schema is not None else task.context
    if not (context and context.strip()):
        return goal
    return text("task_message").format(context=context, goal=goal)


def new_subagent_id(index: int) -> str:
    return f"sa-{index}-{secrets.token_hex(4)}"


def open_options(family: Family, subagent_id: str, overlay: str) -> SessionOptions:
    """The child's options: the parent's, as a `subagent` conversation with its own budget and the
    `delegation.model` / `provider` / `reasoning_effort` pins."""
    orchestrator = is_orchestrator(family)
    blocked = tuple(t for t in BLOCKED_TOOLSETS if not (orchestrator and t == "delegation"))
    limit = max_iterations(family.config)
    parent = family.options
    spec = ChildSpec(parent_id=family.parent_id, subagent_id=subagent_id, depth=family.depth + 1, overlay=overlay,
                     surface_platform=parent.child.surface_platform if parent.child else parent.platform,
                     disabled_toolsets=blocked, max_iterations=limit,
                     model_config={"_delegate_from": family.parent_id, "max_iterations": limit or _UNLIMITED,
                                   "_subagent_id": subagent_id})
    pinned = section(family.config)
    return replace(parent, source="subagent", platform="subagent", ignore_rules=True, child=spec,
                   model=str(pinned.get("model") or "") or parent.model,
                   provider=str(pinned.get("provider") or "") or parent.provider,
                   reasoning=str(pinned.get("reasoning_effort") or "") or parent.reasoning, detached_results=False)


def open_child(family: Family, subagent_id: str, overlay: str) -> Session:
    from hermes.agent.session import Session

    return Session.open(family.home, environ=family.environ, cwd=family.cwd,
                        options=open_options(family, subagent_id, overlay), packages=family.packages)


@dataclass(slots=True)
class Child:
    """A built child, waiting to run or running."""

    task: Task
    subagent_id: str
    session: Session
    log: TaskLog | None
    home: Home
    brief: str | None = None           # a `continue`'s message, sent bare instead of the task brief
    started_at: float = field(default_factory=time.time)
    running: bool = False

    def run(self, on_event: Callable[[Event], None] | None = None) -> dict[str, Any]:
        """Run the task to its entry; the child's session is closed whatever happens."""
        started = time.monotonic()
        tokens = [0, 0]

        def observe(event: Event) -> None:
            if isinstance(event, UsageReported):
                tokens[0] += event.usage.prompt_tokens
                tokens[1] += event.usage.completion_tokens
            if self.log is not None:
                self.log.observe(event)
            if on_event is not None:
                on_event(event)

        try:
            if self.log is not None:
                self.log.line("start", self.task.goal[:500])
            self.running = True
            result = self.session.run_turn(self.brief or first_message(self.task), observe)
            result, verdict = self._checked(result, observe)
            self.running = False
            outcome = entries.Outcome(self.task.index, result, self.session.transcript.messages,
                                      time.monotonic() - started, self.session.route.model, (tokens[0], tokens[1]),
                                      failure_text(result, self.session.route, self.home), verdict)
            entry = entries.build(outcome)
            if self.log is not None:
                self.log.completed(entry)
            return entry
        finally:
            self.running = False
            self.session.end("agent_close")
            self.session.close()

    def _checked(self, result: TurnResult, observe: Callable[[Event], None]) -> tuple[TurnResult,
                                                                                         entries.SchemaVerdict]:
        """An answer that breaks the task's output contract gets exactly one correction turn."""
        contract = self.task.schema
        if contract is None:
            return result, entries.SchemaVerdict()
        errors = schema.validate(result.text, contract)
        if not errors or not result.text.strip() or result.reason is EndReason.INTERRUPTED:
            return result, entries.SchemaVerdict(contract, errors)
        retry = self.session.run_turn(schema.retry_message(errors, contract), observe)
        merged = replace(retry, text=retry.text if retry.text.strip() else result.text,
                         api_calls=result.api_calls + retry.api_calls)
        return merged, entries.SchemaVerdict(contract, schema.validate(retry.text, contract), 1)


def failure_text(result: TurnResult, route: Route, home: Home) -> str:
    """What the user would have been told about a failed model call (`main`'s copy)."""
    failure = result.failure
    if failure is None:
        return ""
    label = route.provider
    reason = failure.reason.value
    key = reason if reason in ("auth", "auth_permanent") else "default"
    shown_home = str(home.path).replace(str(Path.home()), "~", 1)
    copy = text("failure_copy", key).format(label=label, home=shown_home)
    detail = f"HTTP {failure.status}: {failure.message}" if failure.status else failure.message
    return text("failure_copy", "provider_said").format(copy=copy, detail=detail)
