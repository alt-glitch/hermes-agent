"""A conversation's background review, as its session drives it: count each turn, and after an
answered turn that made a review due, fork the conversation on a background thread.

Never for a one-shot, a delegated child, or a host that opts out (cron: `main`'s
`skip_background_review`), nor with `auxiliary.background_review.enabled: false`. The counters run
regardless, as in `main`.
"""

import copy
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes.agent.events import Event
from hermes.agent.review import notices
from hermes.agent.review.cadence import Cadence, Due, enabled
from hermes.agent.review.notices import ReviewSaved
from hermes.agent.review.runner import CANCEL_WAIT, Listener, Reviews
from hermes.core.config.store import Config
from hermes.model import Caller, Cancel
from hermes.tools import ToolContext, ToolSurface

if TYPE_CHECKING:
    from hermes.agent.review import fork


class BackgroundReview:
    def __init__(self, config: Config, *, active: bool, prior_turns: int, window: int | None,
                 caller: Callable[[], Caller]) -> None:
        """*active*: this conversation may review at all; *prior_turns*: the user turns it already
        holds (a resumed one); *window*: the model's context window; *caller*: a fresh way to the
        model for one review (its own retries and credentials, closed after)."""
        self.cadence = Cadence.from_config(config, prior_turns)
        self.reviews = Reviews()
        self._eligible = active                  # this conversation may review at all (a person's /refine)
        self._active = active and enabled(config)  # ... and review by itself
        self._notify = notices.mode(config.get("display.memory_notifications"))
        block = config.get("auxiliary.background_review")
        block = block if isinstance(block, Mapping) else {}
        extra = block.get("extra_tools")
        self._extra = frozenset(name.strip() for name in extra if isinstance(name, str) and name.strip()) \
            if isinstance(extra, list) else frozenset()
        self._budget_input, self._window = block.get("max_input_tokens"), window
        self._caller = caller

    def turn_started(self, offered: frozenset[str], sink: Callable[[Event], None]) -> Callable[[Event], None]:
        """A person's turn supersedes a running review; returns *sink* counting the turn."""
        self.reviews.cancel()
        self.cadence.turn_started(offered)
        return self.cadence.watching(sink)

    def turn_ended(self, answered: bool, snapshot: Sequence[Mapping[str, Any]], *, surface: ToolSurface,
                   tools: ToolContext, request: fork.Request) -> bool:
        """After the turn: start the review it made due when it answered. True when one started."""
        due = self.cadence.turn_ended()
        if not (self._active and answered and due):
            return False
        return self._start(due, "", snapshot, surface=surface, tools=tools, request=request)

    def refine(self, focus: str, snapshot: Sequence[Mapping[str, Any]], *, skills: bool, surface: ToolSurface,
               tools: ToolContext, request: fork.Request) -> bool:
        """`/refine [focus]`: review now, whatever the cadence and `auxiliary.background_review.enabled` say (a
        person asked; `main`'s explicit review, #87250): memory, and skills when the conversation has
        skill_manage. False when this conversation cannot review or another review is still running."""
        if not self._eligible:
            return False
        return self._start(Due(memory=True, skills=skills), focus, snapshot, surface=surface, tools=tools,
                           request=request)

    def _start(self, due: Due, focus: str, snapshot: Sequence[Mapping[str, Any]], *, surface: ToolSurface,
               tools: ToolContext, request: fork.Request) -> bool:
        from hermes.agent.review import fork  # the fork loads when a review starts, not with the session

        plan = fork.Plan(due, self.cadence.memory_store, self._extra, fork.budget(self._budget_input, self._window),
                         focus=focus)
        head = copy.deepcopy(tuple(snapshot))   # the live transcript never reaches the fork's thread
        notify = self._notify

        def work(cancel: Cancel) -> Callable[[], ReviewSaved | None]:
            caller = self._caller()
            try:
                rows = fork.run(head, plan, surface=surface, tools=tools, request=request, cancel=cancel,
                                complete=lambda chat, stop: caller.complete(chat, cancel=stop))
            finally:
                caller.close()
            return lambda: ReviewSaved(notices.summarize(rows[1:], head, notify))

        return self.reviews.start(work)

    def on_saved(self, listener: Listener | None) -> None:
        self.reviews.on_saved(listener)

    def cancel(self, reason: str, wait: float = CANCEL_WAIT) -> None:
        self.reviews.cancel(reason, wait)
