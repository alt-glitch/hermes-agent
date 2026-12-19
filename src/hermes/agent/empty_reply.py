"""`main`'s ladder for a reply with nothing visible in it and no call (agent/turn_empty_response.py): asked again,
never stored, until the ladder runs out.

- After a round of housekeeping tools only (memory, todos, skills, session search, a setup card) whose reply also
  said something: those words were the answer and the turn ends with them (`FALLBACK`).
- After tool results, once per tool round: the request ends with a reminder to go on from them (`AFTER_TOOLS`).
- A reply that only reasoned, twice until a tool round lands: the request ends with a reminder to answer
  (`ONLY_REASONING`); a bare retry would send the same bytes (a thinking-only prefill is dropped before sending)
  and get the same reply.
- Otherwise up to `RETRIES` paid retries after a doubling wait (5 s, capped at 60 s, plus up to half of it), cut short
  when two empties in a row look deterministic (same route and stop, the provider counting no output tokens, or no
  usage and nothing generated): retrying such a reply only bills the whole prompt again.
- A turn a background notice started (a process or delegation that finished, a relayed note), with no tool run since:
  an empty reply means "nothing to add". The turn ends at once, quietly, with `QUIET` stored as its reply (the marker
  a deliberate no-reply leaves, so the next person's message is not merged into the notice).
- Then the reply is the `SENTINEL` row (its reasoning kept beside it), so a later "continue" does not replay
  reasoning, and the turn says why (`failures.explained`, `empty_response_exhausted`).

The reminders only decorate the outgoing request's last row: what is stored, and the cache prefix, stay as they were.
Not built: the switch to
a fallback provider after the retries, and the smaller retry budget for a request priced over $0.25.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.conversation import wire
from hermes.agent.conversation.parts import UserMessage
from hermes.agent.notices import DisplayKind
from hermes.model import AssistantTurn, recovery

AFTER_TOOLS = ("You just executed tool calls but returned an empty response. Please process the tool "
               "results above and continue with the task.")
ONLY_REASONING = ("[System: Your previous response contained only internal reasoning and never produced a "
                  "visible answer or tool call. Do not keep thinking. Produce your final answer as plain text "
                  "now (or make the tool call you were planning).]")
SENTINEL = "(empty)"
EXHAUSTED = "empty_response_exhausted"
QUIET = "[SILENT]"
FALLBACK = "fallback_prior_turn_content"
# `main`'s _HOUSEKEEPING_TOOLS (a round of only these does not make its words narration) and _LINE_IS_REPLY_TOOLS.
HOUSEKEEPING = frozenset({"memory", "todo_list", "skill_manage", "session_search"})
LINE_IS_REPLY = HOUSEKEEPING | {"setup_beat"}
NO_REPLY = "notification_no_reply"
# `main`'s _MACHINERY_DISPLAY_KINDS: the user rows Hermes writes for itself.
MACHINERY = frozenset({DisplayKind.INTERNAL, DisplayKind.PROCESS, DisplayKind.DELEGATION})
REMINDERS = 2
RETRIES = 3

# `main` routes a reply whose content holds these (any case) to the reasoning reminder rather than the after-tools one.
_INLINE = ("<think>", "<thinking>", "<reasoning>")


def inline_thinking(text: str) -> bool:
    lowered = text.lower()
    return any(tag in lowered for tag in _INLINE)


def housekeeping_line(previous: str | None, names: frozenset[str], visible: str) -> str | None:
    """The words a tool round's reply said that stand as the answer if the next reply is empty (`main`'s
    `_last_content_with_tools` while `_last_content_tools_all_housekeeping`): a substantive call makes any earlier
    line narration; words beside housekeeping calls only are the line."""
    line = previous if names <= HOUSEKEEPING else None
    if visible:
        line = visible if names <= LINE_IS_REPLY else None
    return line


def machinery_turn(rows: Sequence[Mapping[str, Any]], typed: Sequence[object]) -> bool:
    """The newest user row is one Hermes wrote for itself and no tool result came after it (`main`'s
    `_notification_turn_without_tool_round`): a tool row first means the model is mid-task on the notice."""
    for row, message in zip(reversed(rows), reversed(typed), strict=True):
        if row.get("role") == "tool":
            return False
        if isinstance(message, UserMessage):
            return wire.display_kind(message) in MACHINERY
    return False


@dataclass(frozen=True, slots=True)
class Attempt:
    """One empty reply of a streak, as `main`'s guard records it (agent/empty_response_guard.py)."""

    signature: tuple[str, str, str]    # model, provider, stop
    counted: bool                      # the provider reported usage with a prompt
    no_output: bool                    # ... and no output or reasoning tokens
    generated: bool                    # the reply carried reasoning


def attempt(reply: AssistantTurn, model: str, provider: str, *, generated: bool) -> Attempt:
    usage = reply.usage
    counted = usage is not None and usage.prompt_tokens > 0
    no_output = counted and usage is not None and usage.completion_tokens + usage.reasoning_tokens == 0
    return Attempt((model, provider, reply.finish.value), counted, no_output, generated)


def deterministic(streak: Sequence[Attempt]) -> bool:
    """Two or more empties of one signature that all prove nothing was generated (fails open on mixed evidence)."""
    if len(streak) < 2 or any(a.signature != streak[0].signature for a in streak):
        return False
    return all(a.counted and a.no_output for a in streak) or all(not a.counted and not a.generated for a in streak)


def wait(retry: int, rng: random.Random | None = None) -> float:
    """`main`'s `jittered_backoff(retry, base_delay=5.0, max_delay=60.0)`."""
    return recovery.backoff(retry, rng or random.Random(), base=5.0, cap=60.0)


def with_hint(messages: Sequence[Mapping[str, Any]], hint: str) -> tuple[Mapping[str, Any], ...]:
    """*messages* with *hint* after the last row's content when that row is the user's or a tool's (`main`'s
    `add_empty_response_retry_hint`); unchanged otherwise."""
    if not messages or messages[-1].get("role") not in ("user", "tool"):
        return tuple(messages)
    tail = messages[-1]
    content = tail.get("content")
    suffix = "\n\n" + hint
    decorated: Any = [*content, {"type": "text", "text": suffix}] if isinstance(content, list) \
        else (content or "") + suffix
    return (*messages[:-1], {**tail, "content": decorated})
