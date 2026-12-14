"""The "Waiting on teammates" strip's words against `main`'s: every (receipt status, admission status, open prompt)
gives the same strip state and failure reason, and every message the same preview (main's
bots/delivery_status.py `delivery_state`, `_failure_reason`, `_preview`).

The messages are drawn by Hypothesis once per run (signatures, the notify-only marker, whitespace runs, the 140
character edge, non-ASCII) and sent to `main` in one batch.
"""

import itertools

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.gateway.bots.door import preview
from hermes.gateway.bots.waits import delivery_state, failure_reason

pytestmark = requires_baseline

RECEIPTS = ["queued", "claimed", "canonical", "settled", "failed", "cancelled", "ambiguous", "", "other"]
ADMISSIONS = [None, "queued", "started", "terminal", "unknown", "other"]
WAITING = [None, "", "clarify", "approval"]
REASONS = ["", "rate_limit", "cancelled", "provider_quota_limit"]

MAIN = """
import json, sys
from bots.delivery_status import delivery_state, _failure_reason, _preview
grid, texts = json.load(sys.stdin)
states = [delivery_state(r, a, w) for r, a, w in grid]
reasons = [_failure_reason({"status": r, "reason": why}, a) for r, a, w, why in
           [(r, a, w, why) for (r, a, w) in grid for why in %s]]
print(json.dumps([states, reasons, [_preview(t) for t in texts]]))
""" % (REASONS,)

SIGNATURES = st.sampled_from(["", "Message from 🤖 Dawn (@default): ", "Message from 🤖 Dawn (@default): "
                              "[no reply needed] ", "Message from x): ", "message from 🤖 A (@a): ", "): "])
BODIES = st.text(st.characters(codec="utf-8", exclude_categories=("Cs",)), max_size=170) | st.builds(
    lambda n, c: c * n, st.integers(135, 145), st.sampled_from(["a", "é", " ", "\n", "🤖"]))


def _texts() -> list[str]:
    drawn: list[str] = []

    @settings(max_examples=300, database=None, suppress_health_check=list(HealthCheck))
    @given(SIGNATURES, BODIES)
    def draw(signature: str, body: str) -> None:
        drawn.append(signature + body)

    draw()
    return drawn


def test_strip_state_reason_and_preview_match_main() -> None:
    grid = list(itertools.product(RECEIPTS, ADMISSIONS, WAITING))
    texts = _texts()
    states, reasons, previews = run_baseline(MAIN, [grid, texts])
    assert [delivery_state(r, a, w) for r, a, w in grid] == states
    assert [failure_reason(r, why, a) for r, a, _w in grid for why in REASONS] == reasons
    mismatched = [(t, mine, theirs) for t, mine, theirs in zip(texts, map(preview, texts), previews, strict=True)
                  if mine != theirs]
    assert mismatched == []
