"""The batch budget (`main`'s `enforce_turn_budget`, #23767) over random batches: fitting a batch never
adds characters, leaves a batch that fits untouched, never saves a result twice, and stops over the room
only when every result it could still shrink is already a file notice.

A batch is a list of results (plain text of random size, some already saved to a file by their own cap),
fitted after `settled` characters of earlier results of the same batch (the sequential path) in a room
scaled from a random context window.
"""

from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import Budget, ToolContext, fit_batch, result_chars
from hermes.tools.registry.spillover import PERSISTED_TAG, cap
from hermes.tools.registry.types import ConversationState, Status, ToolOutcome

SAVED = f"{PERSISTED_TAG}\nThis tool result was too large (300,000 characters, 293.0 KB).\nFull output saved to: /x\n"
results = st.lists(st.one_of(st.integers(0, 150_000).map(lambda n: "y" * n), st.just(SAVED)), min_size=1, max_size=6)
windows = st.one_of(st.none(), st.integers(4_000, 400_000))


def _ctx(home: Path, window: int | None) -> ToolContext:
    environ = {"HOME": str(home)}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState(), budget=Budget.for_window(window))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(texts=results, settled=st.integers(0, 250_000), window=windows)
@example(texts=["y" * 1962], settled=14039, window=4000)   # kept whole: its notice would be longer (area run 19-12)
def test_fitting_a_batch_never_adds_and_stops_only_when_nothing_shrinks(tmp_path: Path, texts: list[str],
                                                                       settled: int, window: int | None) -> None:
    ctx = _ctx(tmp_path, window)
    batch = [(ToolCall(f"c{i}", "terminal", "{}"), ToolOutcome(t, Status.OK)) for i, t in enumerate(texts)]
    fitted = fit_batch(batch, ctx, settled)
    before = settled + sum(map(len, texts))
    after = settled + sum(map(result_chars, fitted))
    room = ctx.budget.per_batch
    assert after <= before
    if before <= room:
        assert [o.content for o in fitted] == texts
    for original, outcome in zip(texts, fitted, strict=True):
        if original == SAVED:
            assert outcome.content == SAVED
    if after > room:
        # Over the room only when every result still whole is no longer than its notice would be (the notice
        # itself, as `cap` writes it for that call: its length follows the saved file's path, so a bound guessed
        # from the temporary directory's name was wrong by a few characters on longer paths).
        for i, (original, outcome) in enumerate(zip(texts, fitted, strict=True)):
            notice = cap(original, "terminal", f"c{i}", 0, tmp_path)
            assert outcome.content.startswith(PERSISTED_TAG) or len(original) <= len(notice)
