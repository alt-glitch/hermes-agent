"""A reviewed list is invalidated by changes to any segment, even an undisplayed ancestor."""

import time
from contextlib import closing
from pathlib import Path

import pytest

from hermes.store import retention
from hermes.store.session_dump import SessionMatch
from hermes.store.sessions import DeleteRefused, open_state


def test_preview_guards_the_entire_conversation_and_estimate_counts_the_bytes(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.executescript("""
            INSERT INTO sessions (id, source, parent_session_id, started_at, ended_at, end_reason)
            VALUES ('retired-parent', 'cli', NULL, 1, 2, 'compression'),
                   ('retired-tip', 'cli', 'retired-parent', 3, 4, 'closed'),
                   ('kept-chat', 'cli', NULL, 1, NULL, NULL);
            INSERT INTO messages (session_id, role, content, timestamp) VALUES ('retired-tip', 'user', 'µ', 3);
        """))
        match = SessionMatch(source="cli")
        archive = retention.Archive()
        preview = db.read(lambda conn: retention.preview(conn, match, archive))
        assert [r.id for r in preview.rows] == ["retired-tip"]
        assert set(preview.targets) == {"retired-tip", "retired-parent"}
        sizes = db.read(lambda conn: retention.estimate(conn, match))
        assert (sizes.total_sessions, sizes.prunable_sessions) == (3, 2)
        assert sizes.prunable_bytes >= len("retired-tipuserµ".encode())
        db.write(lambda conn: conn.execute("INSERT INTO messages (session_id, role, content, timestamp) "
                                          "VALUES ('retired-parent', 'user', 'late', 10)"))
        with pytest.raises(DeleteRefused):
            db.write(lambda conn: retention.apply(conn, match, archive, preview.reviewed, time.time()))
        db.write(lambda conn: conn.execute("UPDATE sessions SET pinned = 1 WHERE id = 'retired-parent'"))
        assert not db.read(lambda conn: retention.preview(conn, match, archive)).targets
        assert db.read(lambda conn: retention.estimate(conn, match)) == retention.Estimate(3, 0, 0)
        assert db.read(lambda conn: conn.execute("SELECT sum(archived) FROM sessions").fetchone()[0]) == 0


def test_post_commit_cleanup_cannot_follow_a_replaced_profile(tmp_path: Path) -> None:
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.store.sessions import SessionStore

    profile = tmp_path / "same-name"
    profile.mkdir()
    owner = ProfileOwner.bind(profile)
    with closing(open_state(profile)) as db:
        profile.rename(tmp_path / "previous-profile")
        (profile / "sessions").mkdir(parents=True)
        artifact = profile / "sessions/reused.json"
        artifact.write_text("other profile")
        retention.remove_transcripts(owner, SessionStore(db), {"reused"})
        assert artifact.read_text() == "other profile"


def test_a_busy_tip_prevents_removing_any_part_of_its_history(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.execute(
            "INSERT INTO sessions (id, source, parent_session_id, started_at, ended_at, end_reason) VALUES"
            " ('stored-root', 'cli', NULL, 1, 2, 'compression'), ('stored-tip', 'cli', 'stored-root', 3, 4, 'close')"))
        match, policy = SessionMatch(source="cli"), retention.Prune()
        plan = db.read(lambda c: retention.preview(c, match, policy))
        assert len(plan.targets) == 2
        result = db.write(lambda c: retention.apply(c, match, policy, plan.reviewed, time.time(),
                                                   busy=lambda sid: sid == "stored-tip"))
        assert result.skipped == 2 and not result.ids
        assert db.read(lambda c: retention.preview(c, match, policy)) == plan
