"""A bot open finds one chat through a restart, newer messages elsewhere and explicit retirement."""

from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio


def test_open_and_retire_a_profile_chat(stdio: Any) -> None:
    peer, log = stdio([{"text": "First reply."}, {"text": "Side reply."}])
    peer.call("session.follow", {"session": None})
    assert peer.call("bots.get")["session"] is None
    opened = peer.call("bots.open")
    session = opened["session"]
    assert opened["created"] and session["title"] == "Bot Chat"
    assert any(e["event"]["kind"] == "sessions.changed" and e["event"]["session"] == session["id"]
               for e in peer.events)
    assert peer.call("sessions.list")["sessions"] == []
    assert conversation.chat_requests(log) == 0

    target = {"session": session["id"]}
    peer.call("session.follow", target)
    peer.call("turn.send", {**target, "request": "first", "text": "Hello there."})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    peer.call("session.follow", {"session": "side"})
    peer.call("turn.send", {"session": "side", "request": "other", "text": "A side question", "create": {}})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    assert [s["id"] for s in peer.call("sessions.list")["sessions"]] == ["side"]

    reopened, _ = stdio([])
    assert reopened.call("bots.get")["session"]["id"] == session["id"]
    same = reopened.call("bots.open")
    assert same["session"]["id"] == session["id"] and not same["created"]
    assert conversation.chat_requests(log) == 2
    rename = reopened.request("sessions.update", {**target, "title": "Renamed"})
    reopened.pump(lambda: rename in reopened.replies)
    assert reopened.replies[rename]["error"]["data"]["kind"] == "conflict"
    assert reopened.call("sessions.update", {**target, "archived": True})["archived"]
    assert reopened.call("bots.get")["session"] is None
    fresh = reopened.call("bots.open")
    assert fresh["created"] and fresh["session"]["id"] != session["id"]
    old = reopened.call("sessions.list", {"archived": True})["sessions"]
    assert [s["id"] for s in old] == [session["id"]]
    assert reopened.call("sessions.messages", target)["messages"][-1]["parts"][0]["text"] == "First reply."
