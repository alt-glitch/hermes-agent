"""Project browsing through the real profile-bound dispatcher with synthetic files."""

import base64
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.integration.test_rpc_session_actions import _chat as compressed
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.rpc import assembly, methods
from hermes.rpc.artifact_files import DirectoryIdentity, folder_entries, read
from hermes.rpc.handlers import workspace, workspace_rename
from hermes.rpc.handlers.completion import Files
from hermes.rpc.server import Call, Connection, Fail
from hermes.rpc.types import SessionId
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state
from hermes.tools import ConversationState, ToolContext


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


def test_guest_owns_compressed_session_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "work"
    root.mkdir()
    (root / "host.txt").write_text("host only")
    app = assembly.start(Home.at(tmp_path / "agent"))
    try:
        app.services.state.write(compressed)
        app.services.state.write(lambda conn: conn.execute("UPDATE sessions SET cwd=?", (str(root),)))
        tip = SessionId("continued")
        row = app.services.catalog.get(tip)
        assert row and row.id == "original1"
        call = Call(Connection(send=lambda _: None), app.services)
        listing = methods.ListWorkspace(session=tip, cwd=str(root))
        page = workspace.list_files(call, listing)
        assert [item.name for item in page.entries] == ["host.txt"]

        # Config says local, but the conversation still holds a guest. Only the lineage root owns it.
        state = ConversationState()
        state.extra["exec.environment"] = SimpleNamespace(
            backend=SimpleNamespace(caps=SimpleNamespace(host_files=False)), key=("ssh", None))
        monkeypatch.setattr(app.services.engine, "active_tools", lambda key: state if key == row.id else None)
        with pytest.raises(Fail, match="separate filesystem"):
            workspace.list_files(call, listing)
        with pytest.raises(Fail, match="separate filesystem"):
            workspace.preview_file(call, methods.PreviewWorkspace(
                session=tip, cwd=str(root), path="host.txt", source=page.source))
        with pytest.raises(Fail, match="separate filesystem"):
            workspace.download(call, methods.DownloadWorkspace(
                session=tip, cwd=str(root), path="host.txt", source=page.source, version="stale"))
        with pytest.raises(Fail, match="separate filesystem"):
            workspace.rename(call, methods.RenameWorkspace(
                session=tip, cwd=str(root), path="host.txt", source=page.source, name="moved", version="stale"))
        assert (root / "host.txt").read_text() == "host only"
        params = methods.CompletePath(prefix="host", reference="file", session=tip)
        assert Files().complete(call, params).items == ()
    finally:
        app.close()


def test_workspace_replaced_at_the_same_path_requires_refresh(tmp_path: Path) -> None:
    home, root = tmp_path / "agent", tmp_path / "project"
    home.mkdir()
    (root / "docs").mkdir(parents=True)
    note = root / "docs" / "plan.txt"
    note.write_bytes(b"first")
    _chat(home, "draft", root)
    params = {"session": "draft", "cwd": str(root)}
    client = Client(home)
    try:
        source = client.ok("files.list", params)["source"]
        preview = {**params, "source": source, "path": "docs/plan.txt"}
        assert base64.b64decode(client.ok("files.preview", preview)["data"]) == b"first"

        root.rename(tmp_path / "retired")
        (root / "docs").mkdir(parents=True)
        note.write_bytes(b"second")
        assert client.fails("files.preview", preview) == "conflict"
        assert client.fails("files.list", {**params, "path": "docs", "source": source}) == "conflict"

        refreshed = client.ok("files.list", params)["source"]
        assert refreshed != source
        assert base64.b64decode(client.ok("files.preview", {**preview, "source": refreshed})["data"]) == b"second"
    finally:
        client.close()


def test_directory_replaced_between_workspace_validation_and_open(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "agent")
    root = tmp_path / "project"
    docs = root / "docs"
    docs.mkdir(parents=True)
    selected = DirectoryIdentity(root, root.lstat())
    root.rename(tmp_path / "retired")
    docs.mkdir(parents=True)
    (docs / "plan.txt").write_bytes(b"another project")
    with pytest.raises(Fail, match="workspace changed"):
        list(folder_entries(home, docs, root=selected))
    with pytest.raises(Fail, match="workspace changed"):
        read(home, str(root), "docs/plan.txt", root=selected)


def test_picker_lists_gateway_folders_and_creates_one_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    home, repo = tmp_path / "agent", tmp_path / "Documents"
    home.mkdir()
    repo.mkdir()
    (tmp_path / ".ssh").mkdir()
    (tmp_path / "alias").symlink_to(repo, target_is_directory=True)
    (tmp_path / "note.txt").write_text("private")
    _chat(home, "chat", repo)
    client = Client(home)
    try:
        first = client.ok("folders.list")
        assert first["path"] == str(tmp_path) and first["folders"] == ["Documents"]
        assert first["parent"] is None
        for hidden in (home, tmp_path / ".ssh", tmp_path / "alias", tmp_path.parent):
            assert client.fails("folders.list", {"path": str(hidden)}) == "not_found"
        page = client.ok("folders.list", {"path": str(repo)})
        assert page["parent"] == str(tmp_path)
        params = {"path": str(repo), "source": page["source"], "name": "New folder"}
        bad = ("", ".", "..", "...", "../escape", "nested/name", "file\\alias", "a:stream", ".hidden", "bad\0")
        for invalid in bad:
            assert client.fails("folders.create", {**params, "name": invalid}) == "invalid_params"
        matrix = repo / "matrix"
        matrix.mkdir()
        parent = client.ok("folders.list", {"path": str(matrix)})
        nested = {"path": str(matrix), "source": parent["source"], "name": "store"}
        assert client.fails("folders.create", nested) == "invalid_params"
        assert not (matrix / "store").exists()
        matrix.rename(tmp_path / "matrix")
        assert client.fails("folders.create", {**params, "session": "chat"}) == "conflict"
        assert client.fails("folders.create", {**params, "session": "missing"}) == "not_found"
        if not page["can_create"]:
            assert client.fails("folders.create", params) == "unsupported"
            return
        created = client.ok("folders.create", params)
        assert created["path"] == str(repo / "New folder")
        assert (repo / "New folder").is_dir()
        assert client.fails("folders.create", params) == "conflict"
        assert client.ok("folders.list", {"path": str(repo)})["folders"] == ["New folder"]
        repo.rename(tmp_path / "removed")
        repo.mkdir()
        assert client.fails("folders.create", params) == "conflict"
        assert not (repo / "New folder").exists()
        assert client.fails("folders.list", {"path": str(repo), "source": page["source"]}) == "conflict"
        (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        assert client.fails("folders.list", {"path": str(repo)}) == "unsupported"
        assert client.fails("folders.create", params) == "unsupported"
    finally:
        client.close()


def test_picker_pages_an_existing_project_outside_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user, repo = tmp_path / "user", tmp_path / "workspace"
    monkeypatch.setenv("HOME", str(user))
    home = user / ".hermes"
    home.mkdir(parents=True)
    repo.mkdir()
    names = [f"Folder {index:03}" for index in range(260)]
    for name in names:
        (repo / name).mkdir()
    client = Client(home)
    try:
        params = {"path": str(repo)}
        assert client.fails("folders.list", params) == "not_found"
        client.ok("projects.open", {"cwd": str(repo)})
        first = client.ok("folders.list", params)
        assert first["more"] and first["parent"] is None and len(first["folders"]) == 256
        page = {**params, "after": first["folders"][-1]}
        assert client.fails("folders.list", page) == "invalid_params"
        last = client.ok("folders.list", {**page, "source": first["source"]})
        assert not last["more"] and first["folders"] + last["folders"] == names
    finally:
        client.close()


def test_picker_rechecks_both_folders_at_the_session_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    home, old, new = tmp_path / "agent", tmp_path / "old", tmp_path / "new"
    home.mkdir()
    old.mkdir()
    new.mkdir()
    _chat(home, "chat", old)
    client = Client(home)
    chat = {"session": "chat"}
    try:
        def picker() -> dict[str, str]:
            page = client.ok("folders.list", {**chat, "path": str(new)})
            return {**chat, "cwd": str(new), "cwd_source": page["source"]}

        first = picker()
        new.rename(tmp_path / "other")
        new.mkdir()
        assert client.fails("sessions.update", first) == "conflict"
        assert client.ok("sessions.get", chat)["cwd"] == str(old)
        second = picker()
        client.ok("sessions.update", {**chat, "cwd": str(tmp_path / "other")})
        assert client.fails("sessions.update", second) == "conflict"
        assert client.fails("sessions.update", {**chat, "cwd_source": "stale"}) == "invalid_params"
        assert client.ok("sessions.update", picker())["cwd"] == str(new)
    finally:
        client.close()


def test_workspace_rename_is_bound_to_one_live_entry_and_never_replaces(tmp_path: Path) -> None:
    home, root = tmp_path / "home", tmp_path / "workspace"
    home.mkdir()
    sub = root / "my notes"
    sub.mkdir(parents=True)
    draft = sub / "draft #1.txt"
    draft.write_text("first")
    (sub / "keep.txt").write_text("keep")
    _chat(home, "here", root)
    _chat(home, "sibling", root)
    client = Client(home)
    params = {"session": "here", "cwd": str(root)}
    try:
        listing = client.ok("files.browse", params)
        folder = {**params, "source": listing["source"], "path": "my notes"}
        page = client.ok("files.browse", folder)
        if not workspace_rename.available():
            assert not listing["can_rename"] and not page["can_rename"]
            assert listing["versions"][sub.name] and page["versions"][draft.name]
            return
        assert page["can_rename"] and listing["can_rename"]
        request = {**folder, "path": "my notes/draft #1.txt", "version": page["versions"][draft.name],
                   "name": "done.txt"}
        assert client.fails("files.rename", {**request, "session": "sibling"}) == "conflict"
        assert client.fails("files.rename", {**request, "name": "keep.txt"}) == "conflict"
        assert (sub / "keep.txt").read_text() == "keep"
        for name in ("", ".", "..", ".env", "auth.json", "path/sub", "a:b", "a\\b", "bad\x00"):
            assert client.fails("files.rename", {**request, "name": name}) == "invalid_params"
        draft.rename(sub / "first")
        draft.write_text("second")
        assert client.fails("files.rename", request) == "conflict"
        fresh = client.ok("files.browse", folder)
        request["version"] = fresh["versions"][draft.name]
        assert client.ok("files.rename", request) == {"name": "done.txt", "directory": False}
        assert not draft.exists()
        assert (sub / "done.txt").read_text() == "second"
        assert (sub / "first").read_text() == "first"
        assert client.fails("files.rename", {**folder, "version": listing["versions"][sub.name],
                                              "name": "finished"}) == "conflict"
        latest = client.ok("files.browse", params)
        assert client.ok("files.rename", {**folder, "version": latest["versions"][sub.name],
                                           "name": "finished"}) == {"name": "finished", "directory": True}
        assert (root / "finished" / "done.txt").read_text() == "second"
        assert (root / "finished" / "keep.txt").read_text() == "keep"
    finally:
        client.close()


def test_workspace_rename_inspects_both_names_and_all_children(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not workspace_rename.available():
        pytest.skip("exclusive directory-relative rename unavailable on this host")
    monkeypatch.setenv("HOME", str(tmp_path))
    home, root = tmp_path / "agent", tmp_path / "project"
    home.mkdir()
    sub = root / "sub"
    sub.mkdir(parents=True)
    child = sub / "readme.txt"
    child.write_text("ok")
    _chat(home, "chat", root)
    client = Client(home)
    try:
        params = {"session": "chat", "cwd": str(root)}

        def denied() -> None:
            page = client.ok("files.browse", params)
            request = {**params, "source": page["source"], "path": "sub",
                       "version": page["versions"]["sub"], "name": "moved"}
            assert client.fails("files.rename", request) == "not_found"
            assert sub.exists() and child.read_text() == "ok" and not (root / "moved").exists()

        for name in ("AGENTS.md", "sub.key", ".hidden", "data.sqlite3", "orders-wal"):
            (sub / name).touch()
            denied()
            (sub / name).unlink()
        extra = sub / "extra"
        extra.symlink_to(tmp_path)
        denied()
        extra.unlink()
        extra.hardlink_to(child)
        denied()
        extra.unlink()
        extra.write_bytes(b"SQLite format 3\x00")
        denied()
        extra.unlink()
        (tmp_path / ".ssh").symlink_to(root / "moved" / "keys")
        denied()
        (tmp_path / ".ssh").unlink()
        page = client.ok("files.browse", params)
        request = {**params, "source": page["source"], "path": "sub", "version": page["versions"]["sub"]}
        assert client.fails("files.rename", {**request, "name": "AGENTS.md"}) == "not_found"
        assert client.fails("files.rename", {**request, "path": "../sub", "name": "ok"}) == "invalid_params"
        assert client.fails("files.rename", {**request, "path": "", "name": "ok"}) == "invalid_params"
        (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        assert client.fails("files.rename", {**request, "name": "moved"}) == "unsupported"
        assert child.read_text() == "ok"
    finally:
        client.close()


def test_rename_rechecks_owner_parent_and_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    item = docs / "file"
    item.write_text("first")
    home = tmp_path / "home"
    home.mkdir()
    _chat(home, "key", root)
    app = assembly.start(Home.at(home))
    try:
        services = app.services
        call = Call(Connection(send=lambda _: None), services)
        params = methods.ListWorkspace(session=SessionId("key"), cwd=str(root))
        page = workspace.browse(call, params)
        nested = replace(params, path="docs", source=page.source)
        entry = workspace.browse(call, nested)
        request = methods.RenameWorkspace(session=params.session, cwd=params.cwd, source=page.source, path="docs/file",
                                           name="renamed", version=entry.versions.get("file", "unavailable"))
        with monkeypatch.context() as patch:
            patch.setattr(workspace_rename, "sys", SimpleNamespace(platform="win32"))
            patch.setattr(os, "supports_dir_fd", set())
            readonly = workspace.browse(call, nested)
            assert not readonly.can_rename and readonly.versions == entry.versions
            check = methods.DownloadWorkspace(session=params.session, cwd=params.cwd, path=request.path,
                                              source=page.source, version=readonly.versions["file"])
            assert base64.b64decode(workspace.download(call, check).data) == b"first"
            with pytest.raises(Fail, match="cannot rename"):
                workspace.rename(call, request)
        if not workspace_rename.available():
            return
        with monkeypatch.context() as patch:
            patch.setattr(services, "home", Home.at(tmp_path / "another"))
            with pytest.raises(Fail, match="workspace changed"):
                workspace.rename(call, request)
        with monkeypatch.context() as patch:
            patch.setattr(services.engine, "processes", lambda _: [SimpleNamespace(finished=False)])
            with pytest.raises(Fail, match="background work"):
                workspace.rename(call, request)
        move = workspace_rename._move

        def race(fd: int, old: str, new: str) -> None:
            with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, dir_fd=fd), "w") as other:
                other.write("other")
            move(fd, old, new)

        with monkeypatch.context() as patch:
            patch.setattr(workspace_rename, "_move", race)
            with pytest.raises(Fail, match="already taken"):
                workspace.rename(call, request)
        assert item.read_text() == "first" and (docs / "renamed").read_text() == "other"
        inspect = workspace_rename._inspect

        def swap(ctx: ToolContext, fd: int, old: Path, new: Path) -> os.stat_result:
            info = inspect(ctx, fd, old, new)
            docs.rename(root / "previous")
            docs.mkdir()
            item.write_text("replacement")
            return info

        monkeypatch.setattr(workspace_rename, "_inspect", swap)
        with pytest.raises(Fail, match="entry changed"):
            workspace.rename(call, replace(request, name="alternate"))
        assert item.read_text() == "replacement"
        assert (root / "previous/file").read_text() == "first"
    finally:
        app.close()


def test_gateway_workspace_never_renames_the_real_home_behind_a_link(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    actual = root / "nested" / "real"
    actual.mkdir(parents=True)
    home = tmp_path / "agent"
    home.symlink_to(actual)
    _chat(home, "chat", root)
    client = Client(home)
    try:
        params = {"session": "chat", "cwd": str(root)}
        page = client.ok("files.browse", params)
        folder = {**params, "source": page["source"], "path": "nested"}
        assert client.ok("files.browse", folder)["entries"] == []
        if workspace_rename.available():
            request = {**folder, "version": page["versions"]["nested"], "name": "moved"}
            assert client.fails("files.rename", request) == "not_found"
            assert home.samefile(actual) and not (root / "moved").exists()
    finally:
        client.close()


def test_gateway_download_rechecks_workspace_source_and_entry_on_every_block(tmp_path: Path) -> None:
    root, home = tmp_path / "project", tmp_path / "agent"
    root.mkdir()
    home.mkdir()
    _chat(home, "selected", root)
    _chat(home, "another", root)
    path = root / "report #1.bin"
    first = b"A" * (1 << 20)
    path.write_bytes(first + b"tail")
    client = Client(home)
    params = {"session": "selected", "cwd": str(root)}
    try:
        listing = client.ok("files.browse", params)
        request = {**params, "source": listing["source"], "path": path.name,
                   "version": listing["versions"][path.name]}
        chunk = client.ok("files.download", request)
        assert chunk["version"] == request["version"]
        assert chunk["size"] == len(first) + 4 and base64.b64decode(chunk["data"]) == first
        rest = {**request, "offset": len(first)}
        assert base64.b64decode(client.ok("files.download", rest)["data"]) == b"tail"
        for offset in (-1, len(first) + 4, 1 << 30):
            assert client.fails("files.download", {**request, "offset": offset}) == "invalid_params"
        for changes in ({"version": "fake"}, {"source": "fake"}, {"session": "another"}):
            assert client.fails("files.download", {**rest, **changes}) == "conflict"
        assert client.fails("files.download", {**rest, "path": "../secrets"}) == "invalid_params"
        (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        assert client.fails("files.download", rest) == "unsupported"
        (home / "config.yaml").unlink()
        path.rename(root / "renamed")
        path.write_bytes(first + b"new!")
        assert client.fails("files.download", rest) == "conflict"
        assert client.fails("files.download", request) == "conflict"
        path.unlink()
        path.symlink_to(root / "renamed")
        assert client.fails("files.download", rest) == "not_found"
        path.unlink()
        path.touch()
        empty = client.ok("files.browse", params)
        block = client.ok("files.download", {**request, "version": empty["versions"][path.name]})
        assert block["data"] == "" and block["size"] == 0
        with path.open("wb") as stream:
            stream.truncate(256 * 1024 * 1024 + 1)
        oversized = client.ok("files.browse", params)
        assert client.fails("files.download", {
            **request, "version": oversized["versions"][path.name]}) == "invalid_params"
    finally:
        client.close()
