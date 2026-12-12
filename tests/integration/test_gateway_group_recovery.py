"""Group stop and publication must address the exact request, even after a restart."""

import asyncio
import threading
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_gateway_reactions import Agent, _until

from hermes.core.home import Home
from hermes.gateway.bots import discussion
from hermes.gateway.bots.rooms import LocalGroups
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.host import App, Ended, Host, Job, start
from hermes.rpc.methods import Send
from hermes.rpc.types import RequestId, SessionId
from hermes.store.records import MessageRecord
from hermes.store.room_sessions import member_session
from hermes.store.rooms import Discussion, GroupMember, RoomBook, RoomId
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
