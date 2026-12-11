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

Names are imported on first use (PEP 562): the trigger reads `_policy` and `_guard` on every turn; the
engine (`_compact` and what it needs) loads when a compaction runs.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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

_LAZY: dict[str, tuple[str, str]] = {
    "CompactionPolicy": ("hermes.agent.compaction._policy", "CompactionPolicy"),
    "Gauge": ("hermes.agent.compaction._guard", "Gauge"),
    "Guard": ("hermes.agent.compaction._guard", "Guard"),
    "Outcome": ("hermes.agent.compaction._compact", "Outcome"),
    "Place": ("hermes.agent.compaction._compact", "Place"),
    "Result": ("hermes.agent.compaction._compact", "Result"),
    "Summarize": ("hermes.agent.compaction._compact", "Summarize"),
    "SummaryFailed": ("hermes.agent.compaction._compact", "SummaryFailed"),
    "Window": ("hermes.agent.compaction._plan", "Window"),
    "compact": ("hermes.agent.compaction._compact", "compact"),
    "image_cost": ("hermes.agent.compaction._media", "image_cost"),
    "is_carrier": ("hermes.agent.compaction._rows", "is_carrier"),
    "learn": ("hermes.agent.compaction._media", "learn"),
    "plan": ("hermes.agent.compaction._plan", "plan"),
    "request_tokens": ("hermes.agent.compaction._policy", "request_tokens"),
    "rough": ("hermes.agent.compaction._policy", "rough"),
    "rough_rows": ("hermes.agent.compaction._policy", "rough_rows"),
    "row_price": ("hermes.agent.compaction._policy", "row_price"),
    "stated_window": ("hermes.agent.compaction._policy", "stated_window"),
    "texts": ("hermes.agent.compaction._policy", "texts"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module 'hermes.agent.compaction' has no attribute {name!r}")
    value = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


__all__ = [
    "CompactionPolicy", "Gauge", "Guard", "Outcome", "Place", "Result", "Summarize", "SummaryFailed", "Window",
    "compact", "image_cost", "is_carrier", "learn", "plan", "request_tokens", "rough", "rough_rows", "row_price",
    "stated_window", "texts",
]
