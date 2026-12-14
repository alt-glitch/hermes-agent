"""At most one background review per conversation, on its own thread.

A review starts after an answered turn and never holds up the next one: the next turn (or an
interrupt, or closing the conversation) cancels it and waits at most two seconds for its model
request to stop, as `main` does; a review asked for while one still runs is dropped. What a cut
review already wrote is still reported. The listener hears `ReviewSaved` from the review's thread.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from hermes.agent.review.notices import ReviewSaved
from hermes.model import Cancel
from hermes.model.cancel import Stop, StopIssuer

logger = logging.getLogger(__name__)
CANCEL_WAIT = 2.0

# The review's work: runs its requests under the cancel, then returns how to tell what it wrote.
Work = Callable[[Cancel], Callable[[], ReviewSaved | None]]
Listener = Callable[[ReviewSaved], None]


@dataclass(slots=True)
class _Run:
    cancel: Cancel = field(default_factory=Cancel)
    requests_done: threading.Event = field(default_factory=threading.Event)   # no request will be sent
    finished: threading.Event = field(default_factory=threading.Event)        # reported, thread ending


class Reviews:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._run: _Run | None = None
        self._listener: Listener | None = None
        self.started = 0                # reviews started in this conversation (tests, diagnostics)

    def on_saved(self, listener: Listener | None) -> None:
        self._listener = listener

    def start(self, work: Work) -> bool:
        """Run *work* in the background; False (and nothing runs) while another review is still
        sending requests."""
        with self._lock:
            if self._run is not None and not self._run.requests_done.is_set():
                return False
            run = self._run = _Run()
            self.started += 1
        threading.Thread(target=self._work, args=(run, work), name="bg-review", daemon=True).start()
        return True

    def _work(self, run: _Run, work: Work) -> None:
        report: Callable[[], ReviewSaved | None] | None = None
        try:
            report = work(run.cancel)
        except Exception:  # a review is best effort: it must never reach the conversation
            logger.warning("Background memory/skill review failed", exc_info=True)
        finally:
            run.requests_done.set()
        try:
            saved = report() if report is not None else None
            if saved is not None and saved.phrases and (listener := self._listener) is not None:
                listener(saved)
        except Exception:
            logger.warning("Background review notice failed", exc_info=True)
        finally:
            run.finished.set()

    def cancel(self, reason: str = "superseded by a new live turn", wait: float = CANCEL_WAIT) -> None:
        """Stop the running review's requests; wait up to *wait* seconds for them to stop."""
        with self._lock:
            run = self._run
        if run is None or run.requests_done.is_set():
            return
        run.cancel.set(Stop.by(StopIssuer.REVIEW, reason))
        if not run.requests_done.wait(wait):
            logger.warning("Background review did not stop within %.1fs; proceeding (%s)", wait, reason)

    def join(self, timeout: float | None = None) -> bool:
        """Wait until the current review has reported (tests, shutdown); True when none runs."""
        with self._lock:
            run = self._run
        return run is None or run.finished.wait(timeout)
