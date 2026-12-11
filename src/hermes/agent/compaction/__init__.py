"""Context compaction: when a conversation nears its model's window, the older rows are summarized
by the model and replaced, in place, by the summary; the newest rows stay verbatim.

- `policy`: `CompactionPolicy` (`compression.*` and the window parsed once) and the token
  estimators (`rough`, `rough_rows`, `row_price`, `request_tokens`); `texts.json` holds the wording.
- `row_kinds`: what a row is to compaction (real user turn, summary carrier, visible role), redaction
  and the elision marker.
- `cut_plan`: the pure planner: the head, the old tool results to stub, the window `[start, end)`.
- `stubs`: one-line tool-result stubs and the archive of originals under `cache/pruned/`.
- `summary_input`: the summarizer's input held to 160,000 characters (evenly spaced runs of records).
- `skills`: `[SKILL_PRUNED: ...]` markers for skills leaving the context, the skill rule, protected bodies.
- `media`: which pictures a compaction keeps, and the learned per-picture token price.
- `summary`: the summarizer request (typed turns, fresh or updating form), the grounding and the
  mechanical sections of its reply, and the deterministic fallback summary.
- `assembly`: saving originals and building the new rows with the summary placed.
- `attempt`: one attempt end to end (`compact`), its `Result`.
- `guard`: when an automatic compaction may run (`Gauge`, `Guard`).

Names are imported on first use (PEP 562): the trigger reads `policy` and `guard` on every turn; the
engine (`attempt` and what it needs) loads when a compaction runs.
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.agent.compaction.attempt import Outcome, Place, Result, Summarize, SummaryFailed, compact
    from hermes.agent.compaction.cut_plan import Window, plan
    from hermes.agent.compaction.guard import Gauge, Guard
    from hermes.agent.compaction.media import image_cost, learn
    from hermes.agent.compaction.policy import (
        CompactionPolicy,
        request_tokens,
        rough,
        rough_rows,
        row_price,
        stated_window,
        texts,
    )
    from hermes.agent.compaction.row_kinds import Entry, is_carrier, read, rows_of

_LAZY: dict[str, tuple[str, str]] = {
    "CompactionPolicy": ("hermes.agent.compaction.policy", "CompactionPolicy"),
    "Gauge": ("hermes.agent.compaction.guard", "Gauge"),
    "Guard": ("hermes.agent.compaction.guard", "Guard"),
    "Outcome": ("hermes.agent.compaction.attempt", "Outcome"),
    "Place": ("hermes.agent.compaction.attempt", "Place"),
    "Result": ("hermes.agent.compaction.attempt", "Result"),
    "Summarize": ("hermes.agent.compaction.attempt", "Summarize"),
    "SummaryFailed": ("hermes.agent.compaction.attempt", "SummaryFailed"),
    "Window": ("hermes.agent.compaction.cut_plan", "Window"),
    "compact": ("hermes.agent.compaction.attempt", "compact"),
    "image_cost": ("hermes.agent.compaction.media", "image_cost"),
    "Entry": ("hermes.agent.compaction.row_kinds", "Entry"),
    "is_carrier": ("hermes.agent.compaction.row_kinds", "is_carrier"),
    "read": ("hermes.agent.compaction.row_kinds", "read"),
    "rows_of": ("hermes.agent.compaction.row_kinds", "rows_of"),
    "learn": ("hermes.agent.compaction.media", "learn"),
    "plan": ("hermes.agent.compaction.cut_plan", "plan"),
    "request_tokens": ("hermes.agent.compaction.policy", "request_tokens"),
    "rough": ("hermes.agent.compaction.policy", "rough"),
    "rough_rows": ("hermes.agent.compaction.policy", "rough_rows"),
    "row_price": ("hermes.agent.compaction.policy", "row_price"),
    "stated_window": ("hermes.agent.compaction.policy", "stated_window"),
    "texts": ("hermes.agent.compaction.policy", "texts"),
}


def __getattr__(name: str) -> object:
    target = _LAZY.get(name)
    if target is None and name in __all__:
        return importlib.import_module(f"{__name__}.{name}")  # a declared submodule
    if target is None:
        raise AttributeError(f"module 'hermes.agent.compaction' has no attribute {name!r}")
    value = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


__all__ = [
    "CompactionPolicy",
    "Entry",
    "Gauge",
    "Guard",
    "Outcome",
    "Place",
    "Result",
    "Summarize",
    "SummaryFailed",
    "Window",
    "compact",
    "image_cost",
    "is_carrier",
    "learn",
    "plan",
    "read",
    "request_tokens",
    "rough",
    "rough_rows",
    "row_price",
    "rows_of",
    "stated_window",
    "texts",
]
