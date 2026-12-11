"""The background memory/skill review: after enough turns, a fork of the conversation is asked
whether anything should be saved to memory or skills, writes it, and the user is told.

- `cadence`: `Cadence`, `main`'s two counters (`memory.nudge_interval`,
  `skills.creation_nudge_interval`) and `Due`; `enabled` reads `auxiliary.background_review.enabled`.
- `fork`: `Plan` (which reviews, which tools, the prompt and the refusal) and `run`, the fork's
  requests with the parent's prompt and tools[] (cache parity); nothing stored.
- `notices`: `ReviewSaved` (the event), `Phrase` (a locale key and its fields, rendered by the host),
  `summarize` (`main`'s action lines per `display.memory_notifications`).
- `runner`: `Reviews`, at most one review per conversation on its own thread, cancelled by the next
  turn.
- `background`: `BackgroundReview`, the session's side: count each turn, fork after an answered one.
- `texts.json`: `main`'s prompts and refusals, and the English of the `display.review.*` keys.
"""

from hermes.agent.review.background import BackgroundReview
from hermes.agent.review.cadence import Cadence, Due
from hermes.agent.review.notices import Lookup, Phrase, ReviewSaved

__all__ = ["BackgroundReview", "Cadence", "Due", "Lookup", "Phrase", "ReviewSaved"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["background", "cadence", "fork", "notices", "runner"]
