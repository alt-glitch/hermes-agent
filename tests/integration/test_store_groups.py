"""One log per hosting profile, shared by Desktop, the driver and cron."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.gateway import bots
from hermes.gateway.bots import discussion
from hermes.gateway.bots.rooms import LocalGroups, discussion_limits
from hermes.store import open_state
from hermes.store.rooms import (
    Discussion,
    DiscussionLimits,
    GroupAssignment,
    GroupMember,
    GroupSettings,
    Refused,
    RoomBook,
    RoomId,
    Routing,
    addressed,
    append,
    compact,
)

TEAM = (GroupMember("default", "dawn", "Dawn"), GroupMember("eve", "dusk", "Eve"))
ROOM = RoomId("design")
AUTHORITY = "install:" + "a" * 32


@pytest.mark.parametrize("invalid", [None, [], {"max_rounds": True}, {"max_messages": 0, "max_rounds": 6},
                                     {"max_messages": 1, "max_rounds": None}, {"max_rounds": "2"},
                                     {"max_rounds": 2.0},
                                     {"max_messages": "private-value"}])
def test_invalid_limits_fall_back_together_without_logging_values(invalid: object, caplog) -> None:
    assert discussion_limits({"hosted_rooms": {"discussion": invalid}}) == DiscussionLimits()
    assert "hosted_rooms.discussion" in caplog.text and "private-value" not in caplog.text


def next_discussion(book: RoomBook) -> Discussion:
    turn = book.next_turn(ROOM)
    assert isinstance(turn, Discussion)
    return turn


def test_only_the_new_messages_reach_a_returning_speaker_and_continues_run_out(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        limits = discussion_limits({"hosted_rooms": {"discussion": {"max_rounds": 1}}})
        book = RoomBook(db, "uid:8", AUTHORITY, limits)
        group = book.create(ROOM, "Design", TEAM)
        book.post(ROOM, group.epoch, group.revision, "first", "@dawn old thread")
        assert book.finish(next_discussion(book), text="PASS")
        book.post(ROOM, group.epoch, group.revision, "next", "@dawn new thread")
        for number in range(6):
            turn = book.next_turn(ROOM)
            assert isinstance(turn, Discussion) and turn.member == TEAM[number % 2]
            prompt = discussion._prompt(turn)
            assert "old thread" not in prompt
            assert ("new thread" in prompt) == (number < 2)
            if number:
                assert f"handoff {number - 1}" in prompt
            if number > 1:
                assert f"handoff {number - 2}" not in prompt
            assert book.finish(turn, text=f"@{TEAM[1 - number % 2].handle} handoff {number}")
            paused = book.groups()[0]
            item, = book.pauses(paused)
            assert item.can_continue == (number < 5)
            if item.can_continue:
                book.resolve_pause(paused.version, item.discussion, "continue")
        with pytest.raises(Refused):
            book.resolve_pause(paused.version, item.discussion, "continue")
        book.resolve_pause(paused.version, item.discussion, "stop")
        assert not book.active() and not book.pauses(book.groups()[0])


def test_peer_mentions_survive_reopen_and_a_duplicate_continue_cannot_spend_again(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        book.post(ROOM, group.epoch, group.revision, "post", "@Dawn please review")
        first = book.next_turn(ROOM)
        assert isinstance(first, Discussion) and first.member == TEAM[0]
        assert book.finish(first, text="@Dusk your turn")
    with closing(open_state(tmp_path)) as db, closing(open_state(tmp_path)) as other:
        book, peer = (RoomBook(connection, "uid:8", AUTHORITY) for connection in (db, other))
        second = book.next_turn(ROOM)
        assert isinstance(second, Discussion) and second.member == TEAM[1] and second.round_index == 1
        assert book.finish(second, text="@Dawn one question")
        third = book.next_turn(ROOM)
        assert isinstance(third, Discussion) and third.member == TEAM[0] and third.request != first.request
        assert not book.finish(first, text="stale")
        assert book.finish(third, text="@Dusk check this")
        assert book.next_turn(ROOM) is None and not book.pending(ROOM)
        paused = book.groups()[0]
        item, = book.pauses(paused)
        assert item.messages == 3 and item.can_continue
        with ThreadPoolExecutor(max_workers=2) as pool:
            other_call = pool.submit(peer.resolve_pause, paused.version, item.discussion, "continue")
            here = book.resolve_pause(paused.version, item.discussion, "continue")
            there = other_call.result()
        assert here[0] == there[0] and here[1] != there[1]
        assert not book.pauses(book.groups()[0])
        fourth = book.next_turn(ROOM)
        assert isinstance(fourth, Discussion) and fourth.member == TEAM[1] and fourth.round_index == 3
        assert book.finish(fourth, text="PASS")
        assert not book.active() and not book.finish(fourth, text="too late")


def test_resume_mid_round_preserves_the_original_route_and_never_charges_for_no_delta(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY, DiscussionLimits(max_messages=1))
        group = book.create(ROOM, "Design", TEAM)
        book.post(ROOM, group.epoch, group.revision, "one", "an update")
        assert book.finish(next_discussion(book), text="Initial response")
        paused = book.groups()[0]
        item, = book.pauses(paused)
        changed = book.configure(paused.version, "edit", GroupSettings("new", "private", "auto", ""))
        book.resolve_pause(changed.version, item.discussion, "continue")
        reply = book.next_turn(ROOM)
        assert isinstance(reply, Discussion) and reply.member == TEAM[1]
        assert reply.group.settings == group.settings
        assert book.finish(reply, text="PASS")
        assert not book.active() and book.next_turn(ROOM) is None


def test_pass_and_self_mentions_do_not_wake_anyone_and_a_stop_fences_a_paused_post(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        book.post(ROOM, group.epoch, group.revision, "one", "everyone")
        assert book.finish(next_discussion(book), text="I am @dawn, please check @dusk")
        assert book.finish(next_discussion(book), text="PASS")
        assert not book.active()
        limited = RoomBook(db, "uid:8", AUTHORITY, DiscussionLimits(max_messages=1))
        limited.post(ROOM, group.epoch, group.revision, "two", "an update")
        assert limited.finish(next_discussion(limited), text="first")
        paused = limited.groups()[0]
        item, = limited.pauses(paused)
        assert item.messages == 1
        assert not limited.resolve_pause(paused.version, item.discussion, "stop")[1]
        with pytest.raises(Refused):
            limited.resolve_pause(paused.version, item.discussion, "continue")
        assert not limited.pauses(limited.groups()[0]) and not limited.active()


def test_two_drivers_make_one_router_call_and_stop_discards_the_answer(tmp_path: Path, monkeypatch) -> None:
    entered = threading.Event()
    resume = threading.Event()
    calls = []

    def choose(host, turn):
        calls.append(turn.request)
        entered.set()
        if len(calls) == 1:
            assert resume.wait(10)
        return '{"members":["dawn"]}'

    async def drive(book: RoomBook) -> None:
        host = LocalGroups(Home.at(tmp_path), book.db, lambda _: None, {}, book.limits)
        await discussion._discuss(host, book, ROOM, str(tmp_path))

    monkeypatch.setattr(discussion, "_auto_route", choose)
    with closing(open_state(tmp_path)) as first, closing(open_state(tmp_path)) as second:
        a, b = (RoomBook(db, "uid:8", AUTHORITY) for db in (first, second))
        group = a.create(ROOM, "Design", TEAM)
        room = a.configure(group.version, "config", GroupSettings("", "", "auto", ""))
        a.post(ROOM, room.epoch, room.revision, "ask", "What next?")
        turn = b.next_turn(ROOM)
        assert isinstance(turn, Routing)
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(asyncio.run, drive(a))
            try:
                assert entered.wait(5)
                asyncio.run(drive(b))
                assert calls == [turn.request]
                assert b.finish(turn, cancelled=True)
            finally:
                resume.set()
                running.result(timeout=5)
        assert not a.active()
        assert a.history(ROOM, 0, room.epoch)[1][-1].kind == "turn.cancelled"


def test_router_crash_recovery_rejects_the_previous_owners_answer(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        room = book.configure(group.version, "config", GroupSettings("", "", "auto", ""))
        book.post(ROOM, room.epoch, room.revision, "ask", "What next?")
        turn = book.next_turn(ROOM)
        assert isinstance(turn, Routing)
        assert not book.finish(turn, text='{"members":"everyone"}')
        lost = book.claim_router(turn)
        assert lost is not None

    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        assert book.claim_router(turn) is None
        db.write(lambda conn: conn.execute("UPDATE hosted_room_router_claims SET expires_at = 0"))
        assert not book.finish(lost, text='{"members":"everyone"}')
        replacement = book.claim_router(turn)
        assert replacement and replacement.claim != lost.claim
        assert not book.finish(lost, text='{"members":["dawn"]}')
        assert book.finish(replacement, text='{"members":["dusk"]}')
        assert book.claim_router(turn) is None
        reply = book.next_turn(ROOM)
        assert isinstance(reply, Discussion) and reply.member == TEAM[1] and reply.last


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
        assert isinstance(turn, Discussion) and turn.member == TEAM[1] and turn.last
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


def test_a_lead_cannot_be_removed_and_a_room_with_a_seat_this_gateway_cannot_reach_cannot_be_changed(
        tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        book.create(ROOM, "Design", TEAM)
        db.write(lambda c: append(c, ROOM, AUTHORITY, "settings", "room.context_set", '{"id":"room-control"}',
                                  compact({"routing": "lead", "lead_member_id": "eve"}), 2.0))
        version = book.groups()[0].version
        with pytest.raises(Refused, match="lead"):
            book.replace_members(version, "edit", (TEAM[0], GroupMember("new", "noon", "Noon")))
        # A peer seat with no gateway pinned (not a shape main writes): nothing changes the room here.
        db.write(lambda c: c.execute("UPDATE hosted_rooms SET members_json ="
                                     " json_set(members_json, '$[1].target.kind', 'peer')"))
        with pytest.raises(Refused, match="cannot reach"):
            book.disband(version)
        with pytest.raises(Refused, match="cannot reach"):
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
        assert isinstance(turn, Discussion) and turn.member == TEAM[1] and turn.last


def test_settings_follow_the_observed_log_and_retries_do_not_overwrite_newer_notes(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        # The original format only knew about purpose and shared notes.
        append_old = compact({"purpose": "Original", "notes": "Context"})
        db.write(lambda c: append(c, ROOM, AUTHORITY, "legacy", "room.context_set", '{"id":"room-control"}',
                                  append_old, 2.0))
        settings = GroupSettings("  Build\n a plan ", "  Draft\nTwo  ", "lead", "eve")
        with pytest.raises(Refused, match="changed"):
            book.configure(group.version, "first", settings)
        previous = book.groups()[0]
        assert previous.settings == GroupSettings("Original", "Context", "everyone", "")
        for invalid in (replace(settings, purpose="a" * 501), replace(settings, notes="🌍" * 1025),
                        replace(settings, lead_member_id="missing"), replace(settings, lead_member_id="")):
            with pytest.raises(Refused):
                book.configure(previous.version, "first", invalid)
        saved = book.configure(previous.version, "first", settings)
        assert saved.settings == GroupSettings("Build a plan", "Draft\nTwo", "lead", "eve")
        newer = book.configure(saved.version, "second", GroupSettings("", "", "auto", "eve"))
        assert newer.settings == GroupSettings("", "", "auto", "")
        assert book.configure(previous.version, "first", settings) == newer
        with pytest.raises(Refused, match="identifier"):
            book.configure(previous.version, "first", newer.settings)
        assert book.history(ROOM, 0, 0)[0] == newer and newer.latest == 3


@pytest.mark.parametrize(("mode", "answer", "profiles", "fallback"), [
    ("lead", '{"assign":["@Dusk","unknown"]}', ["eve"], False),
    ("lead", 'See {notes}. Pick {"assign":["@Dusk"]} (see {notes})', ["eve"], False),
    ("lead", '{"note":"a } brace"} then {"assign":["dusk","dawn","DUSK"]}', ["default", "eve"], False),
    ("lead", '{"assign":["dusk"]} or {"assign":["dawn"]}', ["eve"], False),
    ("lead", '{"assign":["missing"]} or {"assign":["dusk"]}', ["default"], True),
    ("lead", "not JSON", ["default"], True),
    ("lead", '{"assign":["all"]}', ["default"], True),
    ("auto", '{"members":["dusk"]}', ["eve"], False),
    ("auto", 'See {notes}. Pick {"members":["dusk"]}', ["default", "eve"], True),
    ("auto", '{"members":["dusk","unknown"]}', ["default", "eve"], True),
    ("auto", '{"members":["dusk","@Dusk"]}', ["default", "eve"], True),
    ("auto", '{"members":"everyone"}', ["default", "eve"], False),
])
def test_routing_survives_reopen_without_broadcasting_a_private_answer(
    tmp_path: Path, mode, answer: str, profiles: list[str], fallback: bool,
) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", TEAM)
        room = book.configure(group.version, "config", GroupSettings("Plan", "Notes", mode, "default"))
        book.post(ROOM, room.epoch, room.revision, "question", "What next?")
        route = book.next_turn(ROOM)
        assert isinstance(route, Routing) and (route.lead == TEAM[0]) == (mode == "lead")
        if mode == "auto":
            route = book.claim_router(route)
            assert route is not None
        assert book.finish(route, text=answer)
        assert not book.finish(route, text="late")
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        for profile in profiles:
            reply = book.next_turn(ROOM)
            assert isinstance(reply, Discussion) and reply.member.profile == profile
            assert reply.request != route.request
            assert book.finish(reply, text="Ready")
        _, events, pending = book.history(ROOM, 0, 0)
        assert not pending
        assert events[2].kind == ("room.assignment" if mode == "lead" else "room.routed")
        recipients = () if mode == "auto" and len(profiles) == len(TEAM) else tuple(profiles)
        assert events[2].assignment == GroupAssignment("default" if mode == "lead" else None, recipients, fallback)
        assert all(event.assignment is None for event in events if event.seq != events[2].seq)
        assert all(answer not in event.text for event in events)
        decision = db.read(lambda c: c.execute("SELECT payload_json FROM hosted_room_events WHERE seq=3").fetchone())
        assert json.loads(decision[0])["fallback"] is fallback
        book.post(ROOM, room.epoch, room.revision, "explicit", "@dusk help")
        direct = book.next_turn(ROOM)
        assert isinstance(direct, Discussion) and direct.member == TEAM[1]
        assert book.finish(direct, text="PASS")
        book.post(ROOM, room.epoch, room.revision, "last", "Ask again")
        stopped = book.next_turn(ROOM)
        assert isinstance(stopped, Routing)
        assert book.finish(stopped, cancelled=True)
        assert not book.finish(stopped, text=answer) and not book.active()


def test_a_held_attempt_reopens_at_its_own_generation_and_can_be_held_again(tmp_path: Path) -> None:
    """main's Retry of a deferred peer turn (`reopen_deferred_task`): the same attempt runs again, never a new one
    beside a run the member's computer may already have; it can be held again and reopened again, and only a held
    attempt can be reopened. The first-held event keeps main's id."""
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY, DiscussionLimits())
        group = book.create(ROOM, "Design", TEAM)
        book.post(ROOM, group.epoch, group.revision, "ask", "@dawn what next?")
        turn = next_discussion(book)
        with pytest.raises(Refused):
            book.reopen(ROOM, turn.request, 1)   # not held
        for held_times in (1, 2):
            assert book.defer(turn)
            held = book.peek(ROOM)
            assert held is not None and (held.attempt, held.held) == (1, True)
            assert not book.defer(turn)   # one hold per run of the attempt
            reopened = book.reopen(ROOM, turn.request, 1)
            assert (reopened.attempt, reopened.held, reopened.run_request) == (1, False, turn.request)
            assert next_discussion(book).held is False
            with pytest.raises(Refused):
                book.reopen(ROOM, turn.request, 1)
            ids = [row[0] for row in db.read(lambda conn: conn.execute(
                "SELECT event_id FROM hosted_room_events WHERE kind = 'turn.deferred' ORDER BY seq").fetchall())]
            assert ids == [f"defer-{turn.request}", f"defer-{turn.request}-2"][:held_times]
        assert book.finish(next_discussion(book), text="Done.")
        assert db.read(lambda conn: conn.execute(
            "SELECT COUNT(*) FROM state_meta WHERE key LIKE 'hermes.group.%'").fetchone()[0]) == 0
