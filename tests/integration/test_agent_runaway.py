"""Bound a looping reply before it consumes the turn or becomes the next prompt."""

from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import EndReason, ReasoningDelta, Session, TextDelta


@pytest.mark.parametrize("channel", ["text", "reasoning"])
def test_stream_stops_mid_loop_and_the_next_turn_starts_clean(tmp_path: Path, channel: str) -> None:
    loop = "cycling forever " * 2000
    with provider(tmp_path, [{channel: loop}, {"text": "Recovered."}]) as (home, env, log), \
            Session.open(home, environ=env, cwd=tmp_path) as session:
        events = []
        result = session.run_turn("start", events.append)
        assert result.reason is EndReason.TRUNCATED
        assert "repetition loop" in result.error and "stream was stopped" in result.notice
        assert result.api_calls == 1 and not result.text
        visible = sum(len(e.text) for e in events if isinstance(e, (ReasoningDelta, TextDelta)))
        assert 0 < visible < len(loop)
        assert all("cycling forever" not in str(row) for row in session.transcript.messages)
        assert session.run_turn("next").text == "Recovered."
        assert "cycling forever" not in str(bodies(log)[-1]["messages"])


def test_truncated_repetition_is_not_continued(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "Stuck. " * 200, "finish": "length"}, {"text": "No."}]) as (home, env, log), \
            Session.open(home, environ=env, cwd=tmp_path) as session:
        result = session.run_turn("go")
        assert result.reason is EndReason.TRUNCATED
        assert "continuing would only produce more repeated text" in result.notice
        assert len(bodies(log)) == 1


def test_deliberate_short_repetition_and_long_distinct_rows_are_kept(tmp_path: Path) -> None:
    short = "Stuck. " * 200
    batch = "\n".join(("A long prefix " * 10) + str(i) for i in range(150))
    with provider(tmp_path, [{"text": short}, {"text": batch}]) as (home, env, _), \
            Session.open(home, environ=env, cwd=tmp_path) as session:
        assert session.run_turn("repeat").text.strip() == short.strip()
        assert session.run_turn("list the batch").text == batch


def test_answer_and_reasoning_have_independent_limits(tmp_path: Path) -> None:
    short = "abcdefgh" * 1100
    with provider(tmp_path, [{"text": short, "reasoning": short}]) as (home, env, _), \
            Session.open(home, environ=env, cwd=tmp_path) as session:
        assert session.run_turn("repeat").text == short


def test_detect_a_loop_only_apparent_when_joining_continuations(tmp_path: Path) -> None:
    first = "".join(f"{i:05d}" for i in range(1500))
    last = "abcdefghij" * 1000
    with provider(tmp_path, [{"text": first, "finish": "length"}, {"text": last}]) as (home, env, log), \
            Session.open(home, environ=env, cwd=tmp_path) as session:
        result = session.run_turn("go")
        assert result.reason is EndReason.TRUNCATED and not result.text
        assert "the repeated output was discarded" in result.notice
        assert len(bodies(log)) == 2
        assert all(last not in str(row) for row in session.transcript.messages)
