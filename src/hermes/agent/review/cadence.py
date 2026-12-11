"""When a review is due: `main`'s two counters.

- Memory: user turns since the last memory review (`memory.nudge_interval`, default 10; 0 is off).
  Counted when a turn starts, while the `memory` tool is offered and a memory store is on; the
  turn that reaches the interval is due and the count restarts. The conversation using `memory`
  itself restarts it too.
- Skills: model requests since the last skill review (`skills.creation_nudge_interval`, default
  10; 0 is off), while `skill_manage` is offered. Judged when a turn ends; a plain answer is one
  request. The conversation using `skill_manage` restarts it.

A resumed conversation starts the memory count at its stored user turns modulo the interval, as
`main` hydrates it on the first turn of a process. A counter restarts when its review is due
whether or not the review then runs (the turn may end unanswered), as in `main`.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from hermes.agent.events import Event, MessageStarted, ToolStarted
from hermes.core.config.store import Config


@dataclass(frozen=True, slots=True)
class Due:
    """Which reviews a finished turn asks for."""

    memory: bool = False
    skills: bool = False

    def __bool__(self) -> bool:
        return self.memory or self.skills


def _interval(config: Config, key: str) -> int:
    try:
        value = config.get(key, 10)
        return int(value) if isinstance(value, int | float | str) else 10
    except (TypeError, ValueError):
        return 10


def _on(value: object) -> bool:
    """`main`'s truthiness with a default of on: unset is on, text only when a yes-word."""
    if value is None:
        return True
    return value.strip().lower() in {"1", "true", "yes", "on"} if isinstance(value, str) else bool(value)


@dataclass(slots=True)
class Cadence:
    memory_every: int
    skills_every: int
    memory_store: bool                 # MEMORY.md or USER.md is on (`memory.*_enabled`)
    since_memory: int = 0              # user turns since the last memory review
    since_skills: int = 0              # model requests since the last skill review
    _offered: frozenset[str] = frozenset()
    _memory_due: bool = False

    @classmethod
    def from_config(cls, config: Config, prior_turns: int = 0) -> Cadence:
        memory_every = _interval(config, "memory.nudge_interval")
        store = _on(config.get("memory.memory_enabled")) or _on(config.get("memory.user_profile_enabled"))
        since = prior_turns % memory_every if memory_every > 0 and prior_turns > 0 else 0
        return cls(memory_every, _interval(config, "skills.creation_nudge_interval"), store, since)

    def turn_started(self, offered: frozenset[str]) -> None:
        """A user turn begins with *offered* tools (the conversation's tools[] names)."""
        self._offered, self._memory_due = offered, False
        if self.memory_every > 0 and "memory" in offered and self.memory_store:
            self.since_memory += 1
            if self.since_memory >= self.memory_every:
                self.since_memory, self._memory_due = 0, True

    def watching(self, sink: Callable[[Event], None]) -> Callable[[Event], None]:
        """*sink*, counting the turn's model requests and the conversation's own memory and skill
        writes on the way."""
        def watch(event: Event) -> None:
            self.observe(event)
            sink(event)

        return watch

    def observe(self, event: Event) -> None:
        if isinstance(event, MessageStarted):
            if self.skills_every > 0 and "skill_manage" in self._offered:
                self.since_skills += 1
        elif isinstance(event, ToolStarted):
            if event.call.name == "memory":
                self.since_memory = 0
            elif event.call.name == "skill_manage":
                self.since_skills = 0

    def turn_ended(self) -> Due:
        skills = self.skills_every > 0 and "skill_manage" in self._offered and self.since_skills >= self.skills_every
        if skills:
            self.since_skills = 0
        return Due(self._memory_due, skills)


def enabled(config: Config) -> bool:
    """`auxiliary.background_review.enabled` (default on; anything unreadable leaves it on)."""
    block = config.get("auxiliary.background_review")
    return _on(block.get("enabled")) if isinstance(block, Mapping) else True
