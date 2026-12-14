"""Group stop and publication must address the exact request, even after a restart."""

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_gateway_approvals import Asking
from tests.integration.test_gateway_reactions import Agent, _until

from hermes.core.home import Home, ProfileId
from hermes.gateway.bots import discussion
from hermes.gateway.bots.rooms import LocalGroups
from hermes.rpc.group_types import GroupActivity
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.host import App, Ended, Host, Job, start
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Message, MessageId, PromptId, RequestId, SessionId, TextPart
from hermes.store.admissions import Status
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.room_sessions import member_session
from hermes.store.rooms import Discussion, GroupMember, Refused, RoomBook, RoomId
from hermes.store.sessions import SessionStore

ROOM = RoomId("garden")
TEAM = (GroupMember("default", "dawn", "Dawn"), GroupMember("eve", "dusk", "Eve"))


def post(app: App) -> tuple[RoomBook, Discussion, SessionId]:
    book = RoomBook(app.services.state, "uid:8", "install:" + "a" * 32)
    group = book.create(ROOM, "Garden", TEAM)
    book.post(ROOM, group.epoch, group.revision, "ask", "@dawn what next?")
    turn = book.next_turn(ROOM)
    assert isinstance(turn, Discussion) and turn.member == TEAM[0]
    key = member_session(app.services.state, group, host="default", profile="default")
    return book, turn, session_ref(key)


def test_recovered_reply_does_not_quote_the_next_request(tmp_path: Path) -> None:
    engine = Agent(tmp_path)
    with closing(engine.db), closing(start(Home.at(tmp_path), engine=engine)) as app:
        _, turn, session = post(app)
        discussion._start(app, session, turn, str(tmp_path))
        app.services.live.join(5)
        store = SessionStore(app.services.state)
        for n in range(6):
            store.append(session, MessageRecord("user", f"follow-up {n}", 1.0))
            store.append(session, MessageRecord("assistant", "different request", 2.0))
    engine = Agent(tmp_path)
    with closing(engine.db), closing(start(Home.at(tmp_path), engine=engine)) as app:
        assert discussion._reply(app, session, turn.request) == ("ok", "")


def test_only_the_displayed_answer_survives_compaction_and_rewind(tmp_path: Path) -> None:
    engine = Agent(tmp_path)
    with closing(engine.db), closing(start(Home.at(tmp_path), engine=engine)) as app:
        _, turn, session = post(app)
        discussion._start(app, session, turn, str(tmp_path))
        app.services.live.join(5)
        store = SessionStore(app.services.state)
        store.append(session, MessageRecord("assistant", "private", 1, display_kind="hidden"))
        store.append(session, MessageRecord("assistant", "tool", 2, tool_calls=({"id": "one"},)))
        store.replace_active(session, [
            MessageRecord("user", "summary", 3, uid="summary", summary=True),
            MessageRecord("assistant", "shortened", 4, uid=f"a-{turn.request}"),
        ], "prompt", "[]")
        store.append(session, MessageRecord("user", "another question", 5, uid="retracted"))
        store.append(session, MessageRecord("assistant", "another answer", 6))
        assert store.rewind(session, "retracted") == 2
        assert discussion._reply(app, session, turn.request) == ("ok", "")
        for unavailable in ("retracted", "summary", f"a-{turn.request}", "missing"):
            with pytest.raises(KeyError):
                app.services.catalog.reply_to(session, unavailable)


class SlowAgent(Agent):
    def __init__(self, home: Path) -> None:
        super().__init__(home)
        self.calls: list[Job] = []
        self.release = threading.Event()

    def run(self, job: Job, host: Host) -> Ended:
        outcome = super().run(job, host)
        self.calls.append(job)
        assert self.release.wait(10)
        return outcome


@pytest.mark.parametrize("queued", [False, True], ids=["group-running", "other-running"])
def test_stop_cancels_only_the_requested_group_input(tmp_path: Path, queued: bool) -> None:
    async def scenario() -> None:
        engine = SlowAgent(tmp_path)
        home = Home.at(tmp_path)
        with closing(engine.db), closing(start(home, engine=engine)) as app:
            book, turn, session = post(app)
            live = app.services.live
            groups = LocalGroups(home, app.services.state, lambda _: app, {}, book.limits)
            if queued:
                live.send(Send(session=session, request=RequestId("other"), text="other", mode="queue"),
                          lambda _: True)
            driver = asyncio.create_task(discussion._discuss(groups, book, ROOM, str(tmp_path)))
            try:
                await _until(lambda: bool(engine.calls) and live.ledger.find(session, turn.request) is not None)
                assert book.finish(turn, cancelled=True)
                await asyncio.wait_for(driver, 5)
                assert engine.calls[0].cancel.is_set is not queued
                assert not live.ledger.queued()
            finally:
                engine.release.set()
                await asyncio.to_thread(live.join, 5)
                await driver
            assert [job.request for job in engine.calls] == ["other" if queued else turn.request]
            assert [e.kind for e in book.history(ROOM, 0, turn.group.epoch)[1]] == ["message.user", "turn.cancelled"]
    asyncio.run(scenario())


def test_stop_while_resolving_a_member_does_not_launch_the_old_post(tmp_path: Path, monkeypatch) -> None:
    async def scenario() -> None:
        home = Home.at(tmp_path)
        engine = Agent(tmp_path)
        with closing(engine.db), closing(start(home, engine=engine)) as app:
            book, turn, session = post(app)
            groups = LocalGroups(home, app.services.state, lambda _: app, {}, book.limits)

            def resolve(*args, **kwargs):
                key = member_session(*args, **kwargs)
                assert book.finish(turn, cancelled=True)
                return key

            monkeypatch.setattr(discussion, "member_session", resolve)
            await discussion._discuss(groups, book, ROOM, str(tmp_path))
            await asyncio.to_thread(app.services.live.join, 5)
            assert app.services.live.ledger.find(session, turn.request) is None
            assert not SessionStore(app.services.state).messages(session)
    asyncio.run(scenario())


def test_group_publishes_its_finished_turn_while_a_later_job_runs(tmp_path: Path) -> None:
    async def scenario() -> None:
        home = Home.at(tmp_path)
        engine = Agent(tmp_path)
        with closing(engine.db), closing(start(home, engine=engine)) as app:
            book, turn, session = post(app)
            discussion._start(app, session, turn, str(tmp_path))
            app.services.live.join(5)
        delayed = SlowAgent(tmp_path)
        with closing(delayed.db), closing(start(home, engine=delayed)) as app:
            live = app.services.live
            book = RoomBook(app.services.state, book.owner, book.authority)
            groups = LocalGroups(home, app.services.state, lambda _: app, {}, book.limits)
            try:
                live.send(Send(session=session, request=RequestId("later"), text="later", mode="queue"),
                          lambda _: True)
                await _until(lambda: bool(delayed.calls))
                await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), timeout=3)
                assert live.running(session) == delayed.calls[0].turn
                assert not delayed.calls[0].cancel.is_set
                events = book.history(ROOM, 0, turn.group.epoch)[1]
                assert [(e.author, e.text) for e in events if e.kind == "message.member"] == [("default", "ok")]
            finally:
                delayed.release.set()
                await asyncio.to_thread(live.join, 5)
    asyncio.run(scenario())


class Hung(Agent):
    """A member whose process dies during the turn: it never answers."""

    def __init__(self, home: Path) -> None:
        super().__init__(home)
        self.started = threading.Event()
        self.release = threading.Event()

    def run(self, job: Job, host: Host) -> Ended:
        now = time.time()
        user = MessageRecord(role="user", content=job.text, timestamp=now, uid=job.request)
        SessionStore(self.db).create(SessionRecord(
            id=job.session, source="bot_room", model="m", started_at=now, cwd="/", profile_name="default",
            user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
            billing_base_url="http://x"), user)
        host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),),
                           created_at=now), True)
        self.started.set()
        assert self.release.wait(10)
        return Ended("cancelled")


def _held_after_restart(tmp_path: Path, team: tuple[GroupMember, ...], text: str, scenario) -> None:
    """Start a member turn in one process, then drive the room from another while it is still stuck:
    the second sees the first's input `unknown`, as after a crash."""
    async def run() -> None:
        home = Home.at(tmp_path)
        hung = Hung(tmp_path)
        with closing(hung.db), closing(start(home, engine=hung)) as first:
            book = RoomBook(first.services.state, "uid:8", "install:" + "a" * 32)
            group = book.create(ROOM, "Garden", team)
            book.post(ROOM, group.epoch, group.revision, "ask", text)
            turn = book.next_turn(ROOM)
            assert isinstance(turn, Discussion)
            session = session_ref(member_session(first.services.state, group, host="default",
                                                 profile=turn.member.profile))
            discussion._start(first, session, turn, str(tmp_path))
            assert await asyncio.to_thread(hung.started.wait, 5)

            async def die() -> None:
                """The first process's end: its member conversation is free again."""
                hung.release.set()
                await asyncio.to_thread(first.services.live.join, 5)
                first.close()
            engine = Agent(tmp_path)
            peer = Home.of(tmp_path, ProfileId.parse("eve"))
            peer.path.mkdir(parents=True)
            other = Agent(peer.path)
            try:
                with closing(engine.db), closing(start(home, engine=engine)) as app, \
                        closing(other.db), closing(start(peer, engine=other)) as eve:
                    book = RoomBook(app.services.state, book.owner, book.authority)
                    apps = {"default": app, "eve": eve}
                    groups = LocalGroups(home, app.services.state, apps.get, {}, book.limits)
                    await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), 5)
                    await scenario(app, book, groups, turn, session, die)
            finally:
                await die()
    asyncio.run(run())


def _log(book: RoomBook) -> list[tuple[str, str, str]]:
    events = book.history(ROOM, 0, 0)[1]
    return [(e.kind, e.author, e.text) for e in events if e.kind != "message.user"]


def test_a_turn_lost_with_its_process_holds_the_room_until_retried(tmp_path: Path) -> None:
    """main: an attempt whose run ended with the gateway is deferred (`member_unavailable`), never failed;
    only an explicit Retry runs it again, under a new generation."""
    async def scenario(app: App, book: RoomBook, groups: LocalGroups, turn: Discussion, session: SessionId,
                       die: Callable[[], Awaitable[None]]) -> None:
        held = book.peek(ROOM)
        assert held is not None and held.held and (held.request, held.attempt) == (turn.request, 1)
        assert _log(book) == [("turn.deferred", book.authority, "Turn deferred")]
        # Driving again neither fails nor reruns it.
        await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), 5)
        assert app.services.live.ledger.find(session, held.request + ".2") is None
        with pytest.raises(Refused):
            book.retry(ROOM, turn.request, 2)
        again = book.retry(ROOM, turn.request, 1)
        assert (again.attempt, again.held, again.run_request) == (2, False, turn.request + ".2")
        with pytest.raises(Refused):  # a second click on the same Retry
            book.retry(ROOM, turn.request, 1)
        # The old process still holds the member's conversation: held again, at the new attempt.
        await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), 5)
        assert _log(book)[1:] == [("turn.deferred", book.authority, "Turn deferred")]
        now = book.peek(ROOM)
        assert now is not None and (now.request, now.attempt, now.held) == (turn.request, 2, True)
        await die()
        book.retry(ROOM, turn.request, 2)
        await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), 5)
        assert _log(book)[2:] == [("message.member", "default", "ok"), ("turn.settled", book.authority, "")]
        assert app.services.live.ledger.find(session, turn.request + ".3") is not None
        assert book.peek(ROOM) is None and not book.pending(ROOM)
    _held_after_restart(tmp_path, TEAM, "@dawn what next?", scenario)


def test_a_discarded_turn_lets_its_peers_answer(tmp_path: Path) -> None:
    async def scenario(app: App, book: RoomBook, groups: LocalGroups, turn: Discussion, session: SessionId,
                       die: Callable[[], Awaitable[None]]) -> None:
        with pytest.raises(Refused):
            book.discard(ROOM, turn.request, 2)
        assert book.discard(ROOM, turn.request, 1)
        with pytest.raises(Refused):
            book.discard(ROOM, turn.request, 1)
        await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), 5)
        assert _log(book) == [("turn.deferred", book.authority, "Turn deferred"),
                              ("turn.cancelled", book.authority, "Discarded"),
                              ("message.member", "eve", "ok"), ("turn.settled", book.authority, "")]
        assert not book.pending(ROOM)
    _held_after_restart(tmp_path, TEAM, "@dawn @dusk what next?", scenario)


def test_stop_ends_a_held_discussion(tmp_path: Path) -> None:
    async def scenario(app: App, book: RoomBook, groups: LocalGroups, turn: Discussion, session: SessionId,
                       die: Callable[[], Awaitable[None]]) -> None:
        held = book.next_turn(ROOM)
        assert held is not None and held.held
        assert book.finish(held, cancelled=True)
        assert _log(book)[-1] == ("turn.cancelled", book.authority, "Stopped")
        assert book.peek(ROOM) is None and not book.pending(ROOM)
        with pytest.raises(Refused):
            book.retry(ROOM, turn.request, 1)
    _held_after_restart(tmp_path, TEAM, "@dawn @dusk what next?", scenario)


def test_a_member_approval_is_answered_once_from_the_group(tmp_path: Path) -> None:
    """main's room approvals (tui_gateway/hosted_room_service.py approve_room_task): the group shows the
    member's pending approval with Allow once and Deny only, and answers it for that exact attempt."""
    async def scenario() -> None:
        home = Home.at(tmp_path)
        engine = Asking(tmp_path)
        with closing(engine.db), closing(start(home, engine=engine)) as app:
            book = RoomBook(app.services.state, "uid:8", "install:" + "a" * 32)
            group = book.create(ROOM, "Garden", TEAM)
            book.post(ROOM, group.epoch, group.revision, "ask", "@dawn clean up")
            groups = LocalGroups(home, app.services.state, lambda _: app, {}, book.limits)
            driver = asyncio.create_task(discussion._discuss(groups, book, ROOM, str(tmp_path)))

            def asked() -> GroupActivity | None:
                turn = book.peek(ROOM)
                if turn is None:
                    return None
                activity = GroupActivity.of(turn, groups.member_state(ROOM, turn.request, turn.attempt))
                return activity if activity.answering and activity.answering.approvals else None
            try:
                await _until(lambda: asked() is not None)
                activity = asked()
                assert activity is not None and activity.answering is not None
                (approval,) = activity.answering.approvals
                assert (approval.title, approval.detail, approval.choices) == (
                    "dangerous command", "rm -rf /tmp/x", ("once", "deny"))
                assert not groups.approve(ROOM, activity.task, activity.attempt + 1, approval.prompt, "once")
                assert not groups.approve(ROOM, activity.task, activity.attempt, PromptId("other"), "once")
                assert groups.approve(ROOM, activity.task, activity.attempt, approval.prompt, "once")
                assert not groups.approve(ROOM, activity.task, activity.attempt, approval.prompt, "deny")
                await asyncio.wait_for(driver, 5)
            finally:
                await asyncio.to_thread(app.services.live.join, 5)
            assert [a.decision for a in engine.answers] == ["once"]
            assert ("message.member", "default", "decided:once") in _log(book)
            assert groups.member_state(ROOM, activity.task, activity.attempt) is None
    asyncio.run(scenario())


class Recording(Agent):
    def __init__(self, home: Path) -> None:
        super().__init__(home)
        self.jobs: list[Job] = []

    def run(self, job: Job, host: Host) -> Ended:
        self.jobs.append(job)
        return super().run(job, host)


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def test_a_posted_file_reaches_each_member_once_and_only_its_own_message(tmp_path: Path) -> None:
    """main (gateway/hosted_room_attachments.py, session_hosted_attachments.py): an upload is kept under
    its upload id, bound to one message and the members in the group then, and handed to each member's
    turn on that message; a file whose bytes are not what its type says is refused."""
    async def scenario() -> None:
        home = Home.at(tmp_path)
        engine = Recording(tmp_path)
        peer = Home.of(tmp_path, ProfileId.parse("eve"))
        peer.path.mkdir(parents=True)
        other = Recording(peer.path)
        with closing(engine.db), closing(start(home, engine=engine)) as app, \
                closing(other.db), closing(start(peer, engine=other)) as eve:
            book = RoomBook(app.services.state, "uid:8", "install:" + "a" * 32)
            group = book.create(ROOM, "Garden", TEAM)
            with pytest.raises(Refused, match="does not match"):
                book.upload(ROOM, "u0", "fake.png", "image/png", b"not an image")
            image = book.upload(ROOM, "u1", "plot.png", "image/png", PNG)
            assert book.upload(ROOM, "u1", "plot.png", "image/png", PNG) == image
            with pytest.raises(Refused, match="different file"):
                book.upload(ROOM, "u1", "plot.png", "image/png", PNG + b"\x00")
            notes = book.upload(ROOM, "u2", "notes.txt", "text/plain", b"water the beds")
            files = (image.attachment_id, notes.attachment_id)
            book.post(ROOM, group.epoch, group.revision, "ask", "@dawn @dusk look", files)
            assert book.post(ROOM, group.epoch, group.revision, "ask", "@dawn @dusk look", files)[1]
            with pytest.raises(Refused, match="no longer available"):  # bound to the first message
                book.post(ROOM, group.epoch, group.revision, "again", "and this", (notes.attachment_id,))
            apps = {"default": app, "eve": eve}
            groups = LocalGroups(home, app.services.state, apps.get, {}, book.limits)
            await asyncio.wait_for(discussion._discuss(groups, book, ROOM, str(tmp_path)), 10)
            for recorded, member in ((engine, "default"), (other, "eve")):
                (job,) = recorded.jobs
                assert [(a.name, a.mime, a.size) for a in job.attachments] == [
                    ("plot.png", "image/png", len(PNG)), ("notes.txt", "text/plain", 14)], member
                # main's bound_submission_payload: a document is named to the member by its path, an image is not
                (line,) = [ln for ln in job.text.splitlines() if ln.startswith("[Shared attachment] file: ")]
                copy = Path(line.split(": ", 1)[1])
                assert copy.name == "notes.txt"
                assert await asyncio.to_thread(copy.read_bytes) == b"water the beds"
            post = book.history(ROOM, 0, 0)[1][0]
            assert [(f.name, f.kind) for f in post.attachments] == [("plot.png", "image"), ("notes.txt", "file")]
            assert book.attachment(ROOM, group.epoch, post.event_id, image.attachment_id).sha256
            with pytest.raises(Refused):
                book.file(ROOM, post.event_id, image.attachment_id, "stranger")
    asyncio.run(scenario())


def test_an_abandoned_upload_gives_its_room_and_bytes_back_after_its_hour(tmp_path: Path) -> None:
    """main's `_prune`: an upload no message committed within the hour stops counting, and a blob no file names any
    more is removed; a blob another upload shares stays."""
    engine = Agent(tmp_path)
    with closing(engine.db), closing(start(Home.at(tmp_path), engine=engine)) as app:
        book = RoomBook(app.services.state, "uid:8", "install:" + "a" * 32)
        book.create(ROOM, "Garden", TEAM)
        lone = book.upload(ROOM, "u1", "a.txt", "text/plain", b"only here")
        book.upload(ROOM, "u2", "b.txt", "text/plain", b"shared")
        book.upload(ROOM, "u3", "c.txt", "text/plain", b"shared")
        blobs = tmp_path / "hosted-room-attachments" / "blobs"
        assert len(list(blobs.iterdir())) == 2
        app.services.state.write(lambda conn: conn.execute(
            "UPDATE hosted_room_attachments SET expires_at = 0 WHERE upload_id IN ('u1', 'u2')"))
        book.upload(ROOM, "u4", "d.txt", "text/plain", b"new")
        rows = app.services.state.read(lambda conn: conn.execute(
            "SELECT upload_id FROM hosted_room_attachments ORDER BY upload_id").fetchall())
        assert [r[0] for r in rows] == ["u3", "u4"]
        assert len(list(blobs.iterdir())) == 2     # "only here" removed, "shared" kept for u3, "new" added
        with pytest.raises(Refused):
            book.post(ROOM, 1, 1, "late", "", (lone.attachment_id,))


def test_a_disbanded_rooms_files_go_after_their_grace_and_a_shared_blob_stays(tmp_path: Path) -> None:
    """main's `_prune` (DISBANDED_GRACE_SECONDS, 15 min): a disbanded room's committed files are kept for the grace
    period, then their rows and blob references go and a blob no other file names is removed. Runs before an upload
    and once when the gateway's room driver starts."""
    engine = Agent(tmp_path)
    with closing(engine.db), closing(start(Home.at(tmp_path), engine=engine)) as app:
        book = RoomBook(app.services.state, "uid:8", "install:" + "a" * 32)
        other = RoomId("shed")
        kept = book.create(other, "Shed", TEAM)
        shared = book.upload(other, "s1", "plan.txt", "text/plain", b"shared plan")
        book.post(other, kept.epoch, kept.revision, "keep", "the plan", (shared.attachment_id,))
        group = book.create(ROOM, "Garden", TEAM)
        files = [book.upload(ROOM, "g1", "plan.txt", "text/plain", b"shared plan"),
                 book.upload(ROOM, "g2", "seeds.txt", "text/plain", b"only the garden")]
        book.post(ROOM, group.epoch, group.revision, "post", "files", tuple(f.attachment_id for f in files))
        turn = book.next_turn(ROOM)
        assert isinstance(turn, Discussion) and book.finish(turn, cancelled=True)
        book.disband(next(g for g in book.groups() if g.room_id == ROOM).version)
        blobs = tmp_path / "hosted-room-attachments" / "blobs"

        def garden() -> list[str]:
            return [r[0] for r in app.services.state.read(lambda conn: conn.execute(
                "SELECT state FROM hosted_room_attachments WHERE room_id = ?", (ROOM,)).fetchall())]

        book.sweep()
        assert garden() == ["disbanded", "disbanded"]   # within the grace period
        assert len(list(blobs.iterdir())) == 2
        app.services.state.write(lambda conn: conn.executescript(   # sixteen minutes pass
            "UPDATE hosted_rooms SET disbanded_at = disbanded_at - 960 WHERE room_id = 'garden';"
            "UPDATE hosted_room_attachments SET expires_at = expires_at - 960 WHERE room_id = 'garden';"))
        book.sweep()
        assert garden() == []
        assert len(list(blobs.iterdir())) == 1   # "only the garden" removed; "shared plan" kept for the shed
        assert book.file(other, kept_event(book, other), shared.attachment_id, "default") == b"shared plan"


def kept_event(book: RoomBook, room: RoomId) -> str:
    _, events, _ = book.history(room, 0, 1)
    return next(e.event_id for e in events if e.kind == "message.user")


def test_a_member_input_a_stopped_gateway_queued_runs_after_the_restart_and_answers(tmp_path: Path) -> None:
    """1eb1cf6065, main's driver recovery (tui_gateway/hosted_room_driver.py: queued tasks are requeued, only
    started ones become indeterminate): the gateway stopped while the member's conversation was busy, so the group
    input was admitted but never started. The next gateway's driver must wait for its recovery to run it, not
    publish "could not reply" while the input is still queued."""
    async def run() -> None:
        home = Home.at(tmp_path)
        hung = Hung(tmp_path)
        with closing(hung.db), closing(start(home, engine=hung)) as first:
            book = RoomBook(first.services.state, "uid:8", "install:" + "a" * 32)
            group = book.create(ROOM, "Garden", TEAM)
            book.post(ROOM, group.epoch, group.revision, "ask", "@dawn what next?")
            turn = book.next_turn(ROOM)
            assert isinstance(turn, Discussion) and turn.member == TEAM[0]
            session = session_ref(member_session(first.services.state, group, host="default", profile="default"))
            first.services.live.send(Send(session=session, request=RequestId("busy"), text="busy", mode="queue",
                                          create=NewSession(source="bot_room", cwd=str(tmp_path))),
                                     lambda key: first.services.catalog.get(key) is not None)
            assert await asyncio.to_thread(hung.started.wait, 5)
            discussion._start(first, session, turn, str(tmp_path))
            queued = first.services.live.ledger.find(session, turn.run_request)
            assert queued is not None and queued.status is Status.QUEUED
            first.services.live.close()   # the gateway stops: the queued input stays in the ledger
            hung.release.set()
            await asyncio.to_thread(first.services.live.join, 5)
        engine = Agent(tmp_path)
        peer = Home.of(tmp_path, ProfileId.parse("eve"))
        peer.path.mkdir(parents=True)
        other = Agent(peer.path)
        with closing(engine.db), closing(start(home, engine=engine, recover=False)) as app, \
                closing(other.db), closing(start(peer, engine=other)) as eve:
            book = RoomBook(app.services.state, book.owner, book.authority)
            apps = {"default": app, "eve": eve}
            groups = LocalGroups(home, app.services.state, apps.get, {}, book.limits)
            driving = asyncio.create_task(discussion._discuss(groups, book, ROOM, str(tmp_path)))
            await _until(lambda: ROOM in groups.runs or driving.done())   # it watches the still-queued input
            assert not driving.done()
            await asyncio.to_thread(app.services.live.recover)
            await asyncio.wait_for(driving, 10)
            assert _log(book) == [("message.member", "default", "ok"), ("turn.settled", book.authority, "")]
    asyncio.run(run())
