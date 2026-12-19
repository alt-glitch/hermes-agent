"""What `/compress` says for each outcome the compaction can report, against main's
`summarize_manual_compression` rules (`agent/manual_compression_feedback.py`), for generated row and
token counts: a refusal, an aborted summary or nothing to do is never worded as a rewrite (main
7bf66ec39b), and a provider's error text is redacted before it reaches the user."""

from hypothesis import given
from hypothesis import strategies as st

from hermes.agent import CompactionReport
from hermes.slash.compress import summary

_counts = st.integers(min_value=0, max_value=5000)


@given(st.sampled_from(["nothing", "aborted", "grew"]), _counts, _counts, _counts)
def test_an_unchanged_history_is_never_reported_as_a_rewrite(outcome: str, rows: int, before: int, after: int) -> None:
    found = summary(CompactionReport(outcome, before, after, rows, rows, ""))   # type: ignore[arg-type]
    assert found.noop and not found.headline.startswith(("Compressed:", "Compressed with fallback:"))
    if outcome == "grew":
        assert found.headline == f"Compression refused (summary would grow the conversation): {rows} messages preserved"
        assert found.token_line == f"Approx request size: ~{before:,} tokens (unchanged)"


@given(_counts, _counts, st.integers(min_value=1, max_value=400), st.integers(min_value=0, max_value=399))
def test_a_rewrite_names_both_counts(before: int, after: int, rows: int, kept: int) -> None:
    found = summary(CompactionReport("compacted", before, after, rows, min(kept, rows), ""))
    assert not found.noop
    assert found.headline == f"Compressed: {rows} → {min(kept, rows)} messages"
    assert found.token_line == f"Approx request size: ~{before:,} → ~{after:,} tokens"


def test_a_failed_summary_names_its_reason_redacted() -> None:
    key = "sk-" + "proj-" + "ABCDEFGHIJKLMNOPQRSTUVWX1234"  # joined at run time: no token-shaped committed line
    report = CompactionReport("aborted", 900, 900, 12, 12, f"401 from api: key {key}")
    found = summary(report)
    assert found.headline == "Compression aborted: 12 messages preserved"
    assert found.note.startswith("Summary generation failed; no messages were removed. Reason: 401 from api: key ")
    assert "ABCDEFGHIJKLMNOPQRSTUVWX1234" not in found.note
