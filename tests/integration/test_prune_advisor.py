"""Low space can trigger a question. Only the user's explicit decision can trigger deletion."""

import json
import time
from contextlib import closing
from pathlib import Path

import pytest

from hermes.store import prune_advisor as advisor
from hermes.store.sessions import open_state

GIB = 1024**3
CACHE = ".auto_prune_estimate.json"


@pytest.fixture
def low(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.executescript("""
            INSERT INTO sessions (id, source, started_at, ended_at, pinned) VALUES
                ('huge', 'cli', 2, 4, 0), ('pinned', 'cli', 1, 4, 1), ('open', 'cli', 2, NULL, 0);
            INSERT INTO messages (session_id, role, content, timestamp) VALUES
                ('huge', 'user', zeroblob(80000), 3), ('pinned', 'user', 'x', 3), ('open', 'user', 'y', 3);
        """))
    monkeypatch.setattr(advisor, "disk", lambda _: advisor.Disk(5 * GIB, GIB, 100 * GIB))
    return tmp_path


@pytest.mark.parametrize(("free", "total", "warn"), [
    (1, 5, True), (2, 5, False), (5, 50, False), (5, 51, True), (20, 500, False), (0, 0, False),
])
def test_thresholds(free: int, total: int, warn: bool) -> None:
    assert advisor.Disk(GIB, free * GIB, total * GIB).low is warn


def test_first_launch_reads_no_messages_and_the_refresh_is_weighted_by_bytes(low: Path) -> None:
    ask = advisor.offer(low, {})
    assert ask and ask.cached is None and ask.stale
    assert not (low / CACHE).exists()
    advice = ask.refresh()
    assert advice and advice.prunable == 1 and advice.total == 3
    assert 4 * GIB < advice.reclaim <= 5 * GIB
    assert "hermes sessions optimize" in " ".join(advice.lines())
    next_time = advisor.offer(low, {})
    assert next_time and next_time.cached == advice and not next_time.stale


def test_infrequent_visitors_are_still_asked_from_a_scaled_estimate(low: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    monkeypatch.setattr(sqlite3, "connect", lambda *_a, **_kw: pytest.fail("database read during startup"))
    stored = {"advice_at": time.time() - 2 * 86400,
              "advice": {"retention_days": 90, "db_bytes": 10, "total": 8, "prunable": 4, "reclaim_bytes": 2}}
    (low / CACHE).write_text(json.dumps(stored))
    ask = advisor.offer(low, {})
    assert ask and ask.stale and ask.cached and ask.cached.reclaim == GIB
    (low / "config.yaml").write_text("sessions:\n  retention_days: 45\n")
    ask = advisor.offer(low, {})
    assert ask and ask.stale and ask.cached is None


def test_no_prompt_or_cache_publish_after_snooze_decision_or_handoff(low: Path) -> None:
    ask = advisor.offer(low, {})
    assert ask is not None
    snooze = low / ".auto_prune_prompt.json"
    snooze.write_text(json.dumps({"snoozed_until": time.time() + 10}))
    assert advisor.offer(low, {}) is None
    snooze.write_text('{"snoozed_until":')
    assert advisor.offer(low, {}) is not None
    config = low / "config.yaml"
    for content in ("sessions: [", "sessions:\n  auto_prune: false", "sessions:\n  auto_prune: true"):
        config.write_text(content)
        assert advisor.offer(low, {}) is None
        assert ask.refresh() is None
    config.write_text("")
    (low / "profiles_run_elsewhere").mkdir()
    (low / "profiles_run_elsewhere/default.json").write_text("{}")
    assert advisor.offer(low, {}) is None and ask.refresh() is None
    assert not (low / CACHE).exists()


@pytest.mark.parametrize("answer", ["yes", "no", "", "oops", EOFError(), KeyboardInterrupt()])
def test_only_explicit_answers_persist_and_enter_reminds(low: Path, monkeypatch: pytest.MonkeyPatch,
                                                          answer: str | BaseException) -> None:
    from hermes.cli.repl import retention
    from hermes.core.config.store import ConfigStore

    ask = advisor.offer(low, {})
    assert ask and ask.refresh()

    def respond(_: str) -> str:
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", respond)
    current = advisor.offer(low, {})
    assert current and current.cached
    retention.ask(current)
    expected = {"sessions": {"auto_prune": answer == "yes"}} if answer in ("yes", "no") else {}
    assert ConfigStore(low).user() == expected
    assert (low / ".auto_prune_prompt.json").exists() == (answer in ("", "oops"))


def test_cache_publication_cannot_replace_a_linked_file(low: Path) -> None:
    ask = advisor.offer(low, {})
    assert ask
    other = low / "config.yaml"
    original = "sessions:\n  retention_days: 90\n"
    other.write_text(original)
    (low / CACHE).symlink_to(other)
    assert ask.refresh() is None
    assert other.read_text() == original
