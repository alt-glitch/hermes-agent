"""The review fork: the conversation asked once more, out of band, whether anything is worth keeping.

Its first request is the parent's next request byte for byte (the system message with its
overlay, tools[], the session id and the stable prefix) plus the review prompt as one user message,
so the provider's prompt cache serves it. tools[] stays as advertised; only the review's tools run
(`memory` when memory is under review, the skill tools, `read_file`, `search_files`, and any named
in `auxiliary.background_review.extra_tools`); any other call is refused in `main`'s words. An
unattended review may add to memory but never patch or remove an entry. At most 16 requests and,
over all of them, an input-token budget. Nothing is stored: the fork's rows exist only in its result.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from hermes.agent.conversation.parts import UserMessage
from hermes.agent.review.cadence import Due
from hermes.agent.review.texts import text
from hermes.agent.transcript import Transcript
from hermes.model import AssistantTurn, Cancel, Cancelled, ChatRequest, ModelError, ToolCall
from hermes.tools import ConversationState, Status, ToolContext, ToolOutcome
from hermes.tools.registry.dispatch import normalize
from hermes.tools.registry.dispatch import run as run_tool
from hermes.tools.registry.surface import ToolSurface

MAX_REQUESTS = 16
READ_AND_SKILLS = frozenset({"skills_list", "skill_view", "skill_manage", "read_file", "search_files"})
_DELETES = frozenset({"patch", "remove"})      # `replace` is refused by the tool itself, first
_BUDGET_CAP, _BUDGET_SHARE, _BUDGET_UNKNOWN = 600_000, 0.75, 120_000

Complete = Callable[[ChatRequest, Cancel], AssistantTurn]
Request = Callable[[tuple[Mapping[str, Any], ...], tuple[Mapping[str, Any], ...]], ChatRequest]


@dataclass(frozen=True, slots=True)
class Plan:
    """What one review may do: which reviews are due, whether memory may be written at all, the
    tools a profile admits besides, and its input-token budget (None: unbounded)."""

    due: Due
    memory_on: bool
    extra: frozenset[str] = frozenset()
    budget: int | None = _BUDGET_UNKNOWN
    allowed: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        memory = frozenset({"memory"}) if self.memory_on and self.due.memory else frozenset()
        object.__setattr__(self, "allowed", READ_AND_SKILLS | memory | self.extra)

    def prompt(self) -> str:
        kind = "both" if self.due.memory and self.due.skills else "memory" if self.due.memory else "skills"
        tools = text("only_tools", "memory" if "memory" in self.allowed else "skills")
        extra = text("only_extra").format(tools=self._extra_list()) if self.extra else ""
        return text("prompts", kind) + text("only").format(tools=tools, extra=extra)

    def refusal(self, tool: str) -> str:
        memory = text("denied_memory") if "memory" in self.allowed else ""
        extra = text("denied_extra").format(tools=self._extra_list()) if self.extra else ""
        return text("denied").format(tool=tool, memory=memory, extra=extra)

    def _extra_list(self) -> str:
        return ", ".join(sorted(self.extra))


def budget(configured: Any, window: int | None) -> int | None:
    """`auxiliary.background_review.max_input_tokens` (0 or less: unbounded), else three quarters of
    the model's window, at most 600k; an unknown window gets 120k."""
    try:
        value = int(configured)
    except (TypeError, ValueError):
        if not window or window <= 0:
            return _BUDGET_UNKNOWN
        return min(_BUDGET_CAP, max(1, int(window * _BUDGET_SHARE)))
    return value if value > 0 else None


def run(snapshot: Sequence[Mapping[str, Any]], plan: Plan, *, surface: ToolSurface, tools: ToolContext,
        complete: Complete, request: Request, cancel: Cancel) -> tuple[Mapping[str, Any], ...]:
    """Review the conversation *snapshot* (the parent's next request's messages, system first). Returns
    the fork's own rows, the prompt first; ends early, keeping what it did, on a model error or when
    *cancel* is set (a person's next turn)."""
    head = tuple(snapshot)
    rows = Transcript("")              # formats the fork's rows exactly as the parent's are sent
    rows.append_user(UserMessage.typed(plan.prompt()))
    context = replace(tools, cancel=cancel, state=ConversationState(), ask=None, delegate=None, mutations=None)
    spent = 0
    for _ in range(MAX_REQUESTS):
        if cancel.is_set or (plan.budget is not None and spent >= plan.budget):
            break
        try:
            reply = complete(request((*head, *rows.wire()[1:]), surface.tools), cancel)
        except (ModelError, Cancelled):
            break
        spent += reply.usage.prompt_tokens if reply.usage is not None else 0
        calls = rows.append_assistant(replace(reply, tool_calls=tuple(normalize(c, surface) for c in reply.tool_calls)))
        if not calls:
            break
        for call in calls:
            if cancel.is_set:
                break
            rows.start(call.id)
            rows.add_result(call.id, _dispatch(call, plan, surface, context))
        rows.close_open("interrupted")
    return rows.messages


def _dispatch(call: ToolCall, plan: Plan, surface: ToolSurface, context: ToolContext) -> ToolOutcome:
    if call.name not in plan.allowed:
        return ToolOutcome(json.dumps({"error": plan.refusal(call.name)}, ensure_ascii=False), Status.ERROR)
    if call.name == "memory" and _deletes(call.arguments):
        return ToolOutcome(json.dumps({"error": text("no_deletes"), "success": False}, ensure_ascii=False),
                           Status.ERROR)
    return run_tool(call, surface, context)


def _deletes(arguments: str) -> bool:
    """A memory call that would patch or remove an entry (alone or inside a batch)."""
    try:
        args = json.loads(arguments or "{}")
    except ValueError:
        return False
    if not isinstance(args, dict) or args.get("target") not in ("memory", "user"):
        return False
    ops = args.get("operations")
    if isinstance(ops, list) and ops:
        actions = [op.get("action") for op in ops if isinstance(op, dict)]
        return "replace" not in actions and any(action in _DELETES for action in actions)
    return args.get("action") in _DELETES
