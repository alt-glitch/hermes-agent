"""When an automatic compaction may run.

`Gauge` is the token count each decision reads: the provider's last reading plus an estimate of
only the rows appended since. A compaction voids the reading, and no automatic compaction runs
again until the provider has reported on the compacted request (AC11). A whole-request estimate
over the trigger waits for that reading too, unless the last real one was already over it.

`Guard` holds what blocks a compaction that is due: a cooldown after a failed summary (stored on
the session row, so a resumed process honours it), a short backoff when nothing was compactable,
and the breaker that trips after two compactions the provider says did not get under the trigger.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.agent.compaction._policy import CompactionPolicy, request_tokens, rough_rows

_BACKOFF = 300.0                       # seconds a structural no-op holds automatic compaction
_RECOVERY = 300.0                      # seconds the breaker blocks before one probe is allowed
_LADDER = (60.0, 300.0, 900.0)         # cooldowns for repeated timeouts and truncations


@dataclass(slots=True)
class Gauge:
    tokens: int = 0                    # prompt + completion of the last reading
    rows: int = 0                      # transcript rows that reading covers (its reply included)
    last_prompt: int = 0               # the last real prompt count
    awaiting: bool = False             # compacted since the last reading

    def reading(self, system: str, rows: Sequence[Mapping[str, Any]], tools: Sequence[Mapping[str, Any]],
                policy: CompactionPolicy, *, turn_start: bool = False) -> int | None:
        """The tokens a request would carry, or None when the decision must wait for a reading.
        Without a reading, `main` prices the request it is about to send; at a turn's start it
        also prices the rows it holds, once there are more than its protected ones (or they alone
        reach the trigger), and compacts when either figure is over."""
        if self.awaiting:
            return None
        cost, threshold = policy.image_cost, policy.threshold
        if self.tokens and self.rows <= len(rows):
            return self.tokens + rough_rows(rows, cost, start=self.rows)
        estimate = request_tokens(system, rows, tools, cost, sent=True)
        if turn_start and (len(rows) > policy.protect_first_n + policy.protect_last_n + 1
                           or rough_rows(rows, cost) >= threshold):
            estimate = max(estimate, request_tokens(system, rows, tools, cost))
        return None if estimate >= threshold and self.last_prompt < threshold else estimate

    def observe(self, prompt: int, completion: int, rows: int) -> None:
        self.tokens, self.rows, self.last_prompt, self.awaiting = prompt + completion, rows, prompt, False

    def voided(self) -> None:
        self.tokens = self.rows = 0
        self.awaiting = True


@dataclass(slots=True)
class Guard:
    cooldown_until: float = 0.0        # wall clock; stored
    cooldown_error: str = ""
    ineffective: int = 0               # compactions the provider said did not clear the trigger; stored
    recovery_deadline: float = 0.0     # stored
    backoff_until: float = 0.0
    backoff_rows: int = 0
    verify: bool = False               # judge the next reading against the trigger
    ladders: dict[str, int] = field(default_factory=dict)
    warned: str = ""                   # the blocked kind already warned about

    def blocked(self, now: float, rows: int) -> str | None:
        """Why a due compaction may not run now (`cooldown:<s>`, `structural_backoff:<s>`,
        `ineffective`), or None."""
        if self.backoff_until and rows > self.backoff_rows:
            self.backoff_until = 0.0  # the conversation grew: there may be something to compact now
        for label, until in (("cooldown", self.cooldown_until), ("structural_backoff", self.backoff_until)):
            if until - now > 0:
                return f"{label}:{until - now:.0f}"
        if self.ineffective < 2:
            return None
        if self.recovery_deadline <= 0 or self.recovery_deadline - now > _RECOVERY:
            self.recovery_deadline = now + _RECOVERY
        elif now >= self.recovery_deadline:
            self.recovery_deadline, self.ineffective = 0.0, 1
            return None
        return "ineffective"

    def failed(self, now: float, seconds: float, error: str) -> None:
        """Arm the summary cooldown; a running one is never shortened."""
        self.cooldown_until = max(self.cooldown_until, now + seconds)
        self.cooldown_error = error[:220]

    def ladder(self, kind: str) -> float:
        self.ladders[kind] = self.ladders.get(kind, 0) + 1
        return _LADDER[min(self.ladders[kind], len(_LADDER)) - 1]

    def nothing(self, now: float, rows: int) -> None:
        self.backoff_until, self.backoff_rows = now + _BACKOFF, rows

    def succeeded(self) -> None:
        self.cooldown_until, self.cooldown_error, self.ladders, self.warned = 0.0, "", {}, ""
        self.backoff_until, self.verify = 0.0, True

    def refused(self) -> None:
        self.ineffective += 1

    def judge(self, prompt: int, threshold: int) -> None:
        """The first reading after a compaction says whether it got under the trigger."""
        if prompt < threshold:
            self.ineffective = 0
        elif self.verify:
            self.ineffective += 1
        self.verify = False

    def forced(self) -> None:
        """A manual compaction clears what blocks the automatic one."""
        self.cooldown_until, self.cooldown_error, self.backoff_until = 0.0, "", 0.0
