"""One log per hosting profile, shared by Desktop, the driver and cron."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from hermes.gateway import bots
from hermes.store import open_state
from hermes.store.rooms import GroupMember, Refused, RoomBook, RoomId

TEAM = (GroupMember("default", "dawn", "Dawn"), GroupMember("eve", "dusk", "Eve"))
ROOM = RoomId("design")
AUTHORITY = "install:" + "a" * 32


def test_room_has_one_owner_and_one_cursor_across_reopens(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as first, closing(open_state(tmp_path)) as second:
        a, b = (RoomBook(db, "uid:8", AUTHORITY) for db in (first, second))
        with ThreadPoolExecutor(max_workers=2) as pool:
            other = pool.submit(a.create, ROOM, "Design", TEAM)
            group = b.create(ROOM, "Design", TEAM)
            assert other.result() == group
        assert a.groups() == (group,)
        assert a.history(ROOM, 0, 0) == (group, ())
        for wrong in (RoomBook(first, "uid:18", AUTHORITY), RoomBook(first, "uid:8", "another")):
            assert wrong.groups() == ()
            with pytest.raises(Refused):
                wrong.create(ROOM, "Design", TEAM)
            with pytest.raises(Refused):
                wrong.history(ROOM, 0, 1)
        updated = b.rename(ROOM, group.revision, "Garden")
        with pytest.raises(Refused):
            a.rename(ROOM, group.revision, "Kitchen")
        assert updated.revision == group.revision + 1
        post = bots.Post(ROOM, "watering", "Water", "run1", "Hello @dawn", False)
        assert bots.post(first, AUTHORITY, post, 123.0) == (1, False)
        assert bots.post(second, AUTHORITY, post, 456.0) == (1, True)
    with closing(open_state(tmp_path)) as reopened:
        book = RoomBook(reopened, "uid:8", AUTHORITY)
        saved, events = book.history(ROOM, 0, 0)
        assert (saved.name, saved.latest, saved.members) == ("Garden", 1, TEAM)
        assert [(e.seq, e.label, e.text, e.created_at) for e in events] == [(1, "Water", "Hello @dawn", 123.0)]
        assert book.history(ROOM, 1, saved.epoch)[1] == ()
        assert book.history(ROOM, 1, saved.epoch + 1)[1] == events


@pytest.mark.parametrize("members", [TEAM[:1], TEAM * 4, (TEAM[0], TEAM[0]),
                                     (TEAM[0], GroupMember("evening", "DAWN", "")),
                                     (TEAM[0], GroupMember("moon", "everyone", ""))])
def test_bad_rosters_do_not_reserve_a_room(tmp_path: Path, members: tuple[GroupMember, ...]) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        with pytest.raises(Refused):
            book.create(ROOM, "Design", members)
        assert book.groups() == ()
        assert book.create(ROOM, "Design", TEAM).local
