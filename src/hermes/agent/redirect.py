"""What another thread may do to a running turn besides stopping it: redirect it (`main`'s
`AIAgent.redirect`). A redirect during a model request cancels only that request; the loop then
puts the correction into the conversation and asks again, inside the same turn. During tools it is
a steer. `Live` is the one place both threads meet, under one lock.
"""

import re
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass

from hermes.agent.conversation.parts import Typed, UserMessage
from hermes.agent.notices import Kind, Notice
from hermes.agent.repetition import runaway
from hermes.model import Cancel

# `main`'s words (`agent/conversation_loop.py:_apply_active_turn_redirect`,
# `agent/agent_runtime_helpers_placeholders.py`, `agent/interrupt_control.py:redirect`).
SCAFFOLD = "This response was interrupted by a user correction."
CONTEXT = "Context from the interrupted assistant response."
VISIBLE = "Visible response before the interruption:"
PLACEHOLDER = "[interrupt: no assistant output for this turn]"
LOOP = "[the reply degenerated into a repetition loop and was interrupted]"
ADDITIONAL = "\n\n[Additional user correction]\n"
_THINK = re.compile(
    r"<(think|thinking|reasoning|thought|reasoning_scratchpad)\b[^>]*>.*?(?:</\1>\s*|\Z)", re.I | re.S,
)


def _checkpoint(raw: str) -> str | None:
    """Only visible words. Replaying a repetition loop could restart it (#112764)."""
    text = _THINK.sub("", raw).strip()
    return None if runaway(text) else text


@dataclass(frozen=True, slots=True)
class Correction:
    """The redirects that cut one request, joined as `main` joins them; `uid` is the first one's."""

    text: str
    uid: str | None
    visible: str | None                # None for a repetition loop

    def message(self) -> UserMessage:
        """The user's row: the interruption's context as a notice (the model's copy only), then the
        words."""
        details = [LOOP] if self.visible is None else [VISIBLE, self.visible] if self.visible else []
        checkpoint = "\n\n".join([SCAFFOLD, *details])
        return UserMessage((Notice(Kind.REDIRECT, f"{CONTEXT}\n{checkpoint}"), Typed(self.text)))


class Live:
    """One running turn as other threads see it."""

    def __init__(self, turn: Cancel) -> None:
        self._lock = threading.Lock()
        self._turn = turn
        self._request: Cancel | None = None
        self._tools = False
        self._pending: list[tuple[str, str | None]] = []
        self._partial: list[str] = []
        self.returned: list[tuple[str, str | None]] = []   # corrections the turn could not take

    @contextmanager
    def requesting(self) -> Generator[Cancel]:
        """The cancel of one model request: set by a redirect, or with the turn's own."""
        request = Cancel()
        with self._lock:
            self._request, self._partial = request, []

        def stop() -> None:
            request.set(self._turn.reason or "interrupted")

        try:
            with self._turn.on_cancel(stop):
                yield request
        finally:
            with self._lock:
                self._request = None

    @contextmanager
    def running_tools(self) -> Generator[None]:
        with self._lock:
            self._tools = True
        try:
            yield
        finally:
            with self._lock:
                self._tools = False

    def streamed(self, text: str) -> None:
        with self._lock:
            self._partial.append(text)

    def interrupted_text(self) -> str | None:
        """Only visible words from the request that just stopped, never reasoning deltas."""
        with self._lock:
            partial = "".join(self._partial)
        return _checkpoint(partial)

    def redirect(self, text: str, uid: str | None, steer: Callable[[str, str | None], bool]) -> bool:
        """True when the turn took *text*: as a correction of the request in flight, or as a steer
        while tools run. False when the turn is stopping or between the two (the host then runs it
        as a turn of its own)."""
        with self._lock:
            if self._turn.is_set:
                return False
            tools, request = self._tools, self._request
            if not tools and request is not None:
                self._pending.append((text, uid))
        if tools:
            return steer(text, uid)
        if request is None:
            return False
        request.set("redirected")
        return True

    def give_back(self, correction: Correction) -> None:
        self.returned.append((correction.text, correction.uid))

    def take(self) -> Correction | None:
        """The corrections that cut the request just ended, once."""
        with self._lock:
            pending, self._pending = self._pending, []
            if not pending:
                return None
            partial = "".join(self._partial)
        text = pending[0][0] + "".join(ADDITIONAL + more for more, _uid in pending[1:])
        return Correction(text, pending[0][1], _checkpoint(partial))
