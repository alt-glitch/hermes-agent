"""A user requests a summary of this conversation, without losing the readable history."""

import json
import threading
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_agent_session import _reading, bodies, provider
from tests.integration.test_rpc_settings import Client

from hermes.agent import Session
from hermes.core.home import Home
from hermes.model import Cancel, Cancelled
from hermes.rpc import assembly, methods
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.live.sessions import Busy
from hermes.rpc.types import RequestId


def test_manual_summary_preserves_the_visible_conversation_across_restart(tmp_path: Path) -> None:
    with provider(tmp_path, _reading(tmp_path, 4), measured=True, aux_text="## Goal\nRead the files.") as (
            home, env, log):
        with Session.open(home, environ=env, cwd=tmp_path / "work") as chat:
            params = {"session": str(chat.id)}
            for n in range(4):
                assert chat.run_turn(f"read f{n}.txt").text == f"reply {n}"
        with closing(Client(home.path)) as client:
            before = client.ok("sessions.messages", params)["messages"]
            assert client.ok("session.context_breakdown", params)["source"] == "provider_usage"
            stale = client.call("session.compress", {**params, "through": before[0]["id"]})
            assert stale["error"]["data"]["kind"] == "conflict"
            receipt = client.ok("session.compress", {**params, "through": before[-1]["id"]})
            assert receipt["outcome"] == "compacted"
            assert receipt["tokens_after"] < receipt["tokens_before"]
            assert receipt["rows_after"] < receipt["rows_before"]
            assert "read f0.txt" not in json.dumps(receipt)
            after = client.ok("session.context_breakdown", params)
            assert after["source"] == "local_estimate"
        with closing(Client(home.path)) as client:
            assert client.ok("session.context_breakdown", params) == after
            shown = client.ok("sessions.messages", params)["messages"]
            assert [m["parts"] for m in shown if m["role"] == "user"] == [
                m["parts"] for m in before if m["role"] == "user"]
            assert "read f0.txt" in json.dumps(shown) and "reply 3" in json.dumps(shown)
        assert len([body for body in bodies(log) if not body.get("tools")]) == 1


def test_checkpoint_required_refuses_manual_summary_before_contacting_a_model(tmp_path: Path) -> None:
    with provider(tmp_path, _reading(tmp_path, 4), "compression:\n  checkpoint_required: true\n") as (
            home, env, log):
        with Session.open(home, environ=env, cwd=tmp_path / "work") as chat:
            for n in range(4):
                assert chat.run_turn(f"read f{n}.txt").text == f"reply {n}"
            before = list(chat.transcript.messages)
            result = chat.compact()
            assert result.outcome == "aborted" and "checkpoint" in result.error
            assert list(chat.transcript.messages) == before
        assert all(body.get("tools") for body in bodies(log))


def test_cancel_after_summary_arrives_does_not_replace_the_conversation(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.agent import compacting

    with provider(tmp_path, _reading(tmp_path, 4), measured=True, aux_text="## Goal\nRead.") as (home, env, _):
        with Session.open(home, environ=env, cwd=tmp_path / "work") as chat:
            for n in range(4):
                assert chat.run_turn(f"read f{n}.txt").text == f"reply {n}"
            before = list(chat.transcript.messages)
            cancel = Cancel()
            complete = compacting.complete

            def stop(*args, **kwargs):
                reply = complete(*args, **kwargs)
                cancel.set()
                return reply

            monkeypatch.setattr(compacting, "complete", stop)
            with pytest.raises(Cancelled):
                chat.compact(cancel=cancel)
            assert list(chat.transcript.messages) == before
        with Session.resume(home, chat.id, environ=env) as reopened:
            assert list(reopened.transcript.messages) == before


def test_manual_summary_reserves_the_session_but_never_blocks_stop(tmp_path: Path) -> None:
    with closing(assembly.start(Home.at(tmp_path))) as app:
        live = app.services.live
        key = session_ref("chat")
        with live.compacting(key) as cancel:
            with pytest.raises(Busy):
                live.exclusive(key, lambda: (True, None))
            with pytest.raises(Busy), live.compacting(key):
                pytest.fail("a second summary started")
            with pytest.raises(Busy):
                live.send(methods.Send(session=key, text="another turn", request=RequestId("new")), lambda _: True)
            thread = threading.Thread(target=live.interrupt, args=(key, None))
            thread.start()
            thread.join(3)
            assert not thread.is_alive() and cancel.is_set
        assert live.exclusive(key, lambda: (True, None))
        with live.compacting(key) as shutdown:
            live.close()
            assert shutdown.is_set


@pytest.mark.parametrize("when", ["before", "during", "edit"])
def test_summary_never_archives_unseen_rows(tmp_path: Path, when: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.agent import compacting
    from hermes.store import MessageRecord, SessionStore, open_state

    with provider(tmp_path, _reading(tmp_path, 4), measured=True, aux_text="## Goal\nRead.") as (home, env, log):
        with Session.open(home, environ=env, cwd=tmp_path / "work") as chat:
            for n in range(4):
                assert chat.run_turn(f"read f{n}.txt").text == f"reply {n}"
            before = list(chat.transcript.messages)

            def append() -> None:
                with closing(open_state(home.path)) as db:
                    SessionStore(db).append(chat.id, MessageRecord("user", "arrived outside RPC", 123))

            if when == "edit":
                with closing(open_state(home.path)) as db:
                    db.write(lambda c: c.execute("UPDATE messages SET content = 'edited' WHERE content = 'reply 0'"))
            elif when == "before":
                append()
            else:
                complete = compacting.complete

                def racing(*args, **kwargs):
                    reply = complete(*args, **kwargs)
                    append()
                    return reply

                monkeypatch.setattr(compacting, "complete", racing)
            result = chat.compact()
            assert result.outcome == "aborted" and "changed" in result.error
            assert list(chat.transcript.messages) == before
            assert len([b for b in bodies(log) if not b.get("tools")]) == int(when == "during")
        with Session.resume(home, chat.id, environ=env) as reopened:
            if when == "edit":
                assert len(reopened.transcript.messages) == len(before)
                assert any(m["content"] == "edited" for m in reopened.transcript.messages)
                return
            assert list(reopened.transcript.messages[:-1]) == before
            assert reopened.transcript.messages[-1]["content"] == "arrived outside RPC"
