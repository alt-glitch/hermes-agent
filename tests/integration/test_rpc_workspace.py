"""Project browsing through the real profile-bound dispatcher with synthetic files."""

import base64
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


def _chat(home: Path, key: str, cwd: Path) -> None:
    store = SessionStore(open_state(home))
    try:
        store.create(SessionRecord(id=key, source="desktop", model="m", started_at=1.0, cwd=str(cwd),
                                   profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                                   billing_provider="custom", billing_base_url="http://x"),
                     MessageRecord(role="user", content="hello", timestamp=1.0))
    finally:
        store.db.close()


def test_workspace_uses_the_stored_folder_and_does_not_retarget_after_a_switch(tmp_path: Path) -> None:
    home, root = tmp_path / "home", tmp_path / "repo"
    home.mkdir()
    folder = root / "my notes"
    folder.mkdir(parents=True)
    note = folder / "plan.md"
    note.write_bytes(b"# private plan")
    (root / "node_modules").mkdir()
    (root / "Auth.json").touch()
    (root / ".env").touch()
    other = tmp_path / "other"
    other.mkdir()
    secret = other / "plan.md"
    secret.write_bytes(b"unrelated")
    (root / "alias").symlink_to(other, target_is_directory=True)
    (root / "linked.md").hardlink_to(secret)
    _chat(home, "here", root)
    _chat(home, "sibling", root)
    _chat(home, "wrong", home / "profiles" / "other")
    client = Client(home)
    params = {"session": "here", "cwd": str(root)}
    try:
        result = client.ok("files.list", params)
        assert result["entries"] == [{"name": "my notes", "directory": True}]
        context = {**params, "source": result["source"]}
        assert client.ok("files.list", {**context, "path": "my notes"})["entries"] == [
            {"name": "plan.md", "directory": False}]
        preview = {**context, "path": "my notes/plan.md"}
        assert base64.b64decode(client.ok("files.preview", preview)["data"]) == note.read_bytes()
        assert client.fails("files.list", {**params, "session": "absent"}) == "not_found"
        assert client.fails("files.list", {**params, "cwd": str(other)}) == "conflict"
        assert client.fails("files.preview", {**preview, "session": "sibling"}) == "conflict"
        assert client.fails("files.preview", {**preview, "source": "stale"}) == "conflict"
        assert client.fails("files.list", {"session": "wrong", "cwd": str(home / "profiles/other")}) == "not_found"
        for raw in ("/tmp", "../other", "my notes/../plan.md", r"\server\share", "C:/drive", "weird\x00"):
            assert client.fails("files.preview", {**preview, "path": raw}) == "invalid_params"
        for raw in ("linked.md", "alias/plan.md", "Auth.json", ".env"):
            assert client.fails("files.preview", {**preview, "path": raw}) == "not_found"
        note.unlink()
        note.symlink_to(secret)
        assert client.fails("files.preview", preview) == "not_found"
        (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        assert client.fails("files.list", params) == "unsupported"
        assert client.fails("files.preview", preview) == "unsupported"
    finally:
        client.close()


def test_workspace_pages_are_bounded_and_expire_on_restart(tmp_path: Path) -> None:
    home, root = tmp_path / "agent", tmp_path / "source"
    home.mkdir()
    root.mkdir()
    names = [f"file {i:03}" for i in range(265)]
    for name in names:
        (root / name).touch()
    _chat(home, "files", root)
    params = {"session": "files", "cwd": str(root)}
    client = Client(home)
    try:
        first = client.ok("files.list", params)
        assert first["more"] and len(first["entries"]) == 256
        after = first["entries"][-1]["name"]
        (root / after).unlink()
        page = {**params, "source": first["source"], "after": after}
        last = client.ok("files.list", page)
        assert not last["more"]
        assert [entry["name"] for entry in first["entries"] + last["entries"]] == names
    finally:
        client.close()
    again = Client(home)
    try:
        assert again.fails("files.list", page) == "conflict"
        assert again.ok("files.list", params)["source"] != first["source"]
    finally:
        again.close()
