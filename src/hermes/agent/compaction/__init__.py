"""Context compaction: when a conversation nears its model's window, the older rows are summarized
by the model and replaced, in place, by the summary; the newest rows stay verbatim.

- `_policy`: `CompactionPolicy` (`compression.*` and the window parsed once) and the token
  estimators (`rough`, `rough_rows`, `row_price`, `request_tokens`); `texts.json` holds the wording.
- `_rows`: what a row is to compaction (real user turn, summary carrier, visible role), redaction
  and the elision marker.
- `_plan`: the pure planner: the head, the old tool results to stub, the window `[start, end)`.
- `_stubs`: one-line tool-result stubs and the archive of originals under `cache/pruned/`.
- `_sample`: the summarizer's input held to 160,000 characters (evenly spaced runs of records).
- `_skills`: `[SKILL_PRUNED: ...]` markers for skills leaving the context, the skill rule, protected bodies.
- `_media`: which pictures a compaction keeps, and the learned per-picture token price.
- `_summary`: the summarizer request (typed turns, fresh or updating form), the grounding and the
  mechanical sections of its reply, and the deterministic fallback summary.
- `_assemble`: saving originals and building the new rows with the summary placed.
- `_compact`: one attempt end to end (`compact`), its `Result`.
- `_guard`: when an automatic compaction may run (`Gauge`, `Guard`).
"""

from hermes.agent.compaction._compact import Outcome, Place, Result, Summarize, SummaryFailed, compact
from hermes.agent.compaction._guard import Gauge, Guard
from hermes.agent.compaction._media import image_cost, learn
from hermes.agent.compaction._plan import Window, plan
from hermes.agent.compaction._policy import (
    CompactionPolicy,
    request_tokens,
    rough,
    rough_rows,
    row_price,
    stated_window,
    texts,
)
from hermes.agent.compaction._rows import is_carrier

__all__ = [
    "CompactionPolicy", "Gauge", "Guard", "Outcome", "Place", "Result", "Summarize", "SummaryFailed", "Window",
    "compact", "image_cost", "is_carrier", "learn", "plan", "request_tokens", "rough", "rough_rows", "row_price",
    "stated_window", "texts",
]
