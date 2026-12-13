"""A workspace is the agent's live working directory, scoped to one chat, including on resume."""

import json
from contextlib import closing
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation
from tests.e2e.test_rpc_session_facts import stored_prompt

from hermes.store.projects import FolderPath, NewProject, ProjectSlug, open_projects

world, stdio = conversation.world, conversation.stdio


def test_move_chat_preserves_the_prompt_and_changes_real_tool_directory(stdio: Any, tmp_path: Path) -> None:
    first, second = tmp_path / "initial", tmp_path / "other project"
    for folder in (first, second):
        folder.mkdir()
        (folder / "marker.txt").write_text(folder.name)
    probe = {"tool_calls": [{"name": "terminal", "arguments": {"command": "cat marker.txt"}}]}
    peer, _ = stdio([probe, {"text": "First."}, probe, {"text": "Again."}])
    target = {"session": "workspace"}
    peer.call("session.follow", target)
    peer.call("turn.send", {**target, "request": "a", "text": "read it", "create": {"cwd": str(first)}})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    original = stored_prompt(tmp_path / "home", "workspace")
    assert peer.call("sessions.get", target)["cwd"] == str(first)
    for invalid in ("", ".", str(first / "marker.txt"), str(tmp_path / "missing")):
        request = peer.request("sessions.update", {**target, "cwd": invalid})
        peer.pump(lambda request=request: request in peer.replies)
        assert peer.replies[request]["error"]["data"]["kind"] == "invalid_params"
        assert peer.call("sessions.get", target)["cwd"] == str(first)
    start = len(peer.events)
    assert peer.call("sessions.update", {**target, "cwd": str(second)})["cwd"] == str(second)
    assert any(e["event"]["kind"] == "session.updated" and e["event"]["session"]["cwd"] == str(second)
               for e in peer.events[start:])
    peer.call("turn.send", {**target, "request": "b", "text": "read again"})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    rows = peer.call("sessions.messages", target)["messages"]
    assert [json.loads(row["parts"][0]["content"])["output"].strip() for row in rows
            if row["role"] == "tool"] == [first.name, second.name]
    assert original == stored_prompt(tmp_path / "home", "workspace")
    reopened, _ = stdio(None)
    assert reopened.call("session.info", target)["cwd"] == str(second)


def test_a_moved_endpoint_continues_the_chat_with_its_history(stdio: Any) -> None:
    """As on main, a chat whose custom endpoint moved in config.yaml opens and continues there."""
    peer, log = stdio([{"text": "First."}])
    target = {"session": "changed"}
    peer.call("session.follow", target)
    peer.call("turn.send", {**target, "request": "a", "text": "original", "create": {}})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    rows = peer.call("sessions.messages", target)
    other, _ = stdio([{"text": "Moved."}])   # a new provider address written into config.yaml
    assert other.call("session.info", target)["session"] == "changed"
    assert other.call("sessions.messages", target) == rows
    other.call("session.follow", target)
    other.call("turn.send", {**target, "request": "b", "text": "again"})
    assert other.until("turn.finished")["event"]["outcome"] == "answered"
    turns = [body for line in log.read_text().splitlines() if line and (body := json.loads(line)["body"]).get("tools")]
    assert [m["content"] for m in turns[-1]["messages"] if m["role"] == "user"] == ["original", "again"]


def test_desktop_home_stays_detached_and_cannot_move_mid_turn(stdio: Any, tmp_path: Path) -> None:
    peer, _ = stdio(conversation.CLARIFY_TURN)
    target = {"session": "home-chat"}
    peer.call("session.follow", target)
    peer.call("turn.send", {**target, "request": "a", "text": "pick one", "create": {}})
    peer.until("prompt.opened")
    request = peer.request("sessions.update", {**target, "cwd": str(tmp_path)})
    peer.pump(lambda request=request: request in peer.replies)
    assert peer.replies[request]["error"]["data"]["kind"] == "busy"
    peer.call("turn.interrupt", target)
    peer.until("turn.finished")
    assert peer.call("sessions.get", target)["cwd"] is None


def test_workspace_picker_uses_this_profiles_unarchived_projects(stdio: Any, tmp_path: Path) -> None:
    peer, _ = stdio([])
    assert peer.call("projects.list")["projects"] == []
    path = FolderPath(str(tmp_path))
    with closing(open_projects(tmp_path / "home")) as projects:
        projects.create(NewProject("Here", ProjectSlug("here"), (path,), path))
        old = projects.create(NewProject("Old", ProjectSlug("old"), (), None))
        projects.set_archived(old, True)
    items = peer.call("projects.list")["projects"]
    assert [(p["name"], p["primary_path"]) for p in items] == [("Here", path)]


def test_open_folder_enters_the_closest_project_and_never_duplicates_it(stdio: Any, tmp_path: Path) -> None:
    peer, _ = stdio([])
    folder = tmp_path / "My project"
    nested = folder / "module"
    nested.mkdir(parents=True)
    outer = peer.call("projects.open", {"cwd": str(folder)})
    assert outer["slug"] == "my-project"
    assert peer.call("projects.open", {"cwd": str(nested)}) == outer
    assert peer.call("projects.open", {"cwd": str(folder)}) == outer
    assert peer.call("projects.list")["projects"] == [outer]
    with closing(open_projects(tmp_path / "home")) as projects:
        assert projects.active_id() == outer["id"]
        child = FolderPath(str(nested))
        pid = projects.create(NewProject("Nested", ProjectSlug("nested"), (child,), child))
    assert peer.call("projects.open", {"cwd": str(nested)})["id"] == pid


def test_missing_desktop_folder_cannot_accidentally_start_in_a_different_one(stdio: Any, tmp_path: Path) -> None:
    peer, _ = stdio([])
    cwd = str(tmp_path / "removed")
    sent = {"session": "first", "request": "a", "text": "hello", "create": {"cwd": cwd}}
    for method, params in [("projects.open", {"cwd": cwd}), ("turn.send", sent)]:
        request = peer.request(method, params)
        peer.pump(lambda request=request: request in peer.replies)
        assert peer.replies[request]["error"]["data"]["kind"] == "invalid_params"
    assert peer.call("projects.list")["projects"] == []
    assert peer.call("sessions.list")["sessions"] == []
