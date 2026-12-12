"""One log per hosting profile, shared by Desktop, the driver and cron."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.gateway import bots
from hermes.store import open_state
from hermes.store.rooms import GroupMember, Refused, RoomBook, RoomId, addressed, append, compact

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
        assert a.history(ROOM, 0, 0) == (group, (), ())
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
        saved, events, pending = book.history(ROOM, 0, 0)
        assert pending == (events[0].event_id,)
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


def test_an_edit_is_bound_to_the_observed_log_and_keeps_all_prior_identities(tmp_path: Path) -> None:
    replacement = GroupMember("new", "noon", "Noon")
    updated = (TEAM[0], replacement)
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        original = book.create(ROOM, "Design", TEAM)
        book.post(ROOM, 1, 1, "post", "Please reply @dusk.")
        turn = book.next_turn(ROOM)
        assert turn is not None and turn.member == TEAM[1] and turn.last
        current = turn.group
        assert book.replace_members(current.version, "unchanged", TEAM) == current
        with pytest.raises(Refused, match="discussion"):
            book.replace_members(current.version, "edit", updated)
        with pytest.raises(Refused, match="discussion"):
            book.disband(current.version)
        assert book.finish(turn, cancelled=True)
        with pytest.raises(Refused, match="changed"):
            book.replace_members(original.version, "edit", updated)
        before = book.groups()[0].version
        with pytest.raises(Refused, match="identity"):
            book.replace_members(before, "edit", (replace(TEAM[0], handle="noon"), TEAM[1]))
        edited = book.replace_members(before, "edit", updated)
        assert edited.members == updated and edited.revision == 2
        assert not book.finish(turn, text="late")
        assert book.replace_members(before, "edit", updated) == edited
        with pytest.raises(Refused, match="identifier"):
            book.replace_members(before, "edit", TEAM)
        with pytest.raises(Refused, match="authority"):
            book.replace_members(replace(before, epoch=5), "edit", updated)
        with pytest.raises(Refused, match="former"):
            book.replace_members(edited.version, "steal", (*updated, GroupMember("moon", "DUSK", "Moon")))
        with pytest.raises(Refused, match="former"):
            book.replace_members(edited.version, "swap", (*updated, replace(TEAM[1], handle="moon")))
        assert book.replace_members(edited.version, "restore", TEAM).members == TEAM
        _, events, pending = book.history(ROOM, 0, 1)
        assert not pending
        assert [e.kind for e in events] == ["message.user", "turn.cancelled", "room.members_changed",
                                           "room.members_changed"]
        assert events[2].text == "Added @noon · Removed @dusk"


def test_disband_fences_the_owner_and_keeps_a_retired_identifier(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        with pytest.raises(Refused):
            RoomBook(db, "uid:9", AUTHORITY).disband(group.version)
        with pytest.raises(Refused):
            book.disband(replace(group.version, epoch=2))
        with pytest.raises(Refused):
            book.disband(replace(group.version, revision=2))
        assert book.groups() == (group,)
        book.disband(group.version)
    with closing(open_state(tmp_path)) as reopened:
        book = RoomBook(reopened, "uid:8", AUTHORITY)
        book.disband(group.version)
        assert not book.groups()
        with pytest.raises(Refused):
            book.post(ROOM, 1, 1, "message", "late")
        with pytest.raises(Refused):
            book.create(ROOM, "Design", TEAM)
        with pytest.raises(Refused):
            RoomBook(reopened, "uid:9", AUTHORITY).disband(group.version)
        assert reopened.read(lambda c: c.execute("SELECT room_id FROM hosted_room_retired_ids").fetchall()) == [(ROOM,)]
        assert reopened.read(lambda c: c.execute("SELECT kind FROM hosted_room_events").fetchall()) == [
            ("room.disbanded",)]


def test_a_lead_cannot_be_removed_and_a_peer_room_cannot_be_changed(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        book.create(ROOM, "Design", TEAM)
        db.write(lambda c: append(c, ROOM, AUTHORITY, "settings", "room.context_set", '{"id":"room-control"}',
                                  compact({"routing": "lead", "lead_member_id": "eve"}), 2.0))
        version = book.groups()[0].version
        with pytest.raises(Refused, match="lead"):
            book.replace_members(version, "edit", (TEAM[0], GroupMember("new", "noon", "Noon")))
        db.write(lambda c: c.execute("UPDATE hosted_rooms SET members_json ="
                                     " json_set(members_json, '$[1].target.kind', 'peer')"))
        with pytest.raises(Refused, match="peer"):
            book.disband(version)
        with pytest.raises(Refused, match="peer"):
            book.replace_members(version, "edit", TEAM)


def test_scheduled_reports_wake_only_explicitly_addressed_agents(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        assert addressed(group, "dave@dusk") == TEAM
        assert addressed(group, "@dusk: hello") == TEAM[1:]
        for key, text, notice in [("report", "Ready", False), ("failure", "Ask @all", True),
                                  ("email", "dave@dusk", False)]:
            bots.post(db, AUTHORITY, bots.Post(ROOM, key, key, "run1", text, notice), 123.0)
        assert not book.active()
        assert len(book.history(ROOM, 0, 0)[1]) == 3
        bots.post(db, AUTHORITY, bots.Post(ROOM, "note", "Note", "run1", "Hello @Dusk.", False), 124.0)
        turn = book.next_turn(ROOM)
        assert turn is not None and turn.member == TEAM[1] and turn.last
