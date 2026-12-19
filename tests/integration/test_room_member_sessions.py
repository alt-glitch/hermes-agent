"""The hidden title used by the original room driver must never claim a normal chat."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.store import open_state
from hermes.store.queries import SessionQuery, query
from hermes.store.room_sessions import member_session
from hermes.store.rooms import Group, GroupSettings, Refused, RoomId

GROUP = Group(RoomId("garden"), "Design", (), 1, 1, 0, True, GroupSettings("", "", "everyone", ""),
              "install:" + "a" * 32)


def test_two_workers_reserve_the_same_private_session_before_a_turn(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as a, closing(open_state(tmp_path)) as b:
        with ThreadPoolExecutor(max_workers=2) as pool:
            other = pool.submit(member_session, b, GROUP, host="main", profile="ivy")
            key = member_session(a, GROUP, host="main", profile="ivy")
            assert key == other.result()
        assert a.read(lambda c: c.execute("SELECT id, source, hidden, title FROM sessions").fetchall()) == [
            (key, "bot_room", 1, "Group: garden")]
        assert not b.read(lambda c: query(c, SessionQuery()).rows)
        for host, epoch in (("elsewhere", 1), ("main", 2)):
            with pytest.raises(Refused):
                member_session(a, replace(GROUP, epoch=epoch), host=host, profile="ivy")


@pytest.mark.parametrize(("source", "hidden"), [("desktop", 0), ("desktop", 1), ("bot_room", 0), ("bot_room", 1)])
def test_reopen_only_an_original_hidden_member_chat(tmp_path: Path, source: str, hidden: int) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.execute(
            "INSERT INTO sessions (id, source, hidden, title, started_at)"
            " VALUES ('local-old', ?, ?, 'Group: garden', 1)",
            (source, hidden)))
    with closing(open_state(tmp_path)) as reopened:
        if source == "bot_room" and hidden:
            assert member_session(reopened, GROUP, host="main", profile="ivy") == "local-old"
        else:
            with pytest.raises(Refused):
                member_session(reopened, GROUP, host="main", profile="ivy")
        assert reopened.read(lambda c: c.execute("SELECT id,source,hidden FROM sessions").fetchall()) == [
            ("local-old", source, hidden)]


def test_upgrade_changes_only_the_rewrite_member_session_and_keeps_its_id(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        key = member_session(db, GROUP, host="main", profile="ivy")
        db.write(lambda c: c.execute("UPDATE sessions SET hidden=0, source='group_chat', title='Design' WHERE id=?",
                                     (key,)))
        db.write(lambda c: c.execute("INSERT INTO sessions (id, source, title, started_at)"
                                     " VALUES ('another', 'group_chat', 'Other room', 2)"))
        assert member_session(db, GROUP, host="main", profile="ivy") == key
        listing = "SELECT id,source,hidden,title FROM sessions ORDER BY started_at"
        rows = db.read(lambda c: c.execute(listing).fetchall())
        assert rows == [("another", "group_chat", 0, "Other room"), (key, "bot_room", 1, "Group: garden")]
