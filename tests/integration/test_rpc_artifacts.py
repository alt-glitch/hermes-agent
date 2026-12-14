"""Outputs from old and new chats through Desktop's RPC, on an isolated home."""

import base64
import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from tests.integration.test_rpc_settings import Client
from tests.integration.test_tools_remote_files import _context, _mount

from hermes.agent.conversation import codec, wire
from hermes.agent.conversation.parts import Ending, Upload, UserMessage
from hermes.core.edits import FileEdit
from hermes.core.home import Home
from hermes.rpc import assembly, methods
from hermes.rpc.artifacts import Artifact, DownloadArtifact, ReadArtifact, TerminalSource
from hermes.rpc.handlers.artifacts import artifacts, download_artifact, read_artifact
from hermes.rpc.server import Call, Connection, Fail
from hermes.rpc.types import SessionId
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state
from hermes.tools import Status


def test_library_pages_survive_compaction_and_restart(tmp_path: Path) -> None:
    store = SessionStore(open_state(tmp_path))
    store.create(SessionRecord(id="trip", source="desktop", model="m", started_at=1.0, cwd="/work",
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x"),
                 MessageRecord(role="user", content="MEDIA:/work/private.txt", timestamp=1.0))
    store.append("trip", MessageRecord(role="assistant", content='Saved [a](#media:%2Fwork%2Fnew%20map.png)',
                                      timestamp=2.0))
    store.replace_active("trip", [MessageRecord(role="assistant", summary=True, timestamp=3.0,
                                                 content="MEDIA:/work/summary.txt")], "next", "[]")
    store.append("trip", MessageRecord(role="tool", timestamp=4.0, tool_name="write_file", tool_call_id="a",
                                      content=json.dumps({"files_modified": ["/work/notes.md"]})))
    store.append("trip", MessageRecord(role="assistant", content="Done", timestamp=5.0))
    store.db.close()

    for _ in range(2):
        client = Client(tmp_path)
        try:
            params = {"session": "trip", "limit": 1}
            page = client.ok("sessions.artifacts", params)
            assert page["items"] == [] and page["before"]
            found = []
            while page["before"]:
                page = client.ok("sessions.artifacts", {**params, "before": page["before"]})
                found.extend(page["items"])
            assert [(i["kind"], i["value"], i["label"], i["at"]) for i in found] == [
                ("file", "/work/notes.md", "notes.md", 4),
                ("image", "/work/new map.png", "new map.png", 2),
            ]
            assert client.fails("sessions.artifacts", {"session": "missing"}) == "not_found"
            assert client.fails("sessions.artifacts", {**params, "before": "gone"}) == "not_found"
        finally:
            client.close()


def test_only_visible_deliveries_of_this_chat_are_downloadable(tmp_path: Path) -> None:
    home = tmp_path / "hermes"
    project = tmp_path / "work"
    home.mkdir()
    project.mkdir()
    (project / "delivered.md").write_bytes(b"Hello")
    (project / "unmentioned.md").write_bytes(b"private")
    (project / "my notes.md").write_bytes(b"Notes")
    (project / "example.md").write_bytes(b"example only")
    (project / "config.yaml").write_bytes(b"secret")
    (project / "linked.md").symlink_to(project / "unmentioned.md")
    (project / "copy.md").hardlink_to(project / "unmentioned.md")
    (project / "apparently-safe.md").write_bytes(b"secret")
    (home / "auth.json").symlink_to(project / "apparently-safe.md")
    large = project / "large.zip"
    with large.open("wb") as handle:
        handle.truncate(16 * 1024 * 1024 + 1)
    picture = home / "cache/generated/images/test.png"
    picture.parent.mkdir(parents=True)
    Image.new("RGB", (1200, 600), "red").save(picture)
    foreign = home / "profiles/other/cache/generated/images/test.png"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"other")
    outside = tmp_path / "another.txt"
    outside.write_bytes(b"not part of this project")
    refused = [str(outside), str(foreign), "./config.yaml", "./linked.md", "./copy.md",
               "./apparently-safe.md", "./missing.md", "../another.txt", "https://example.org/another.md"]
    values = ["./delivered.md", str(picture), str(large), *refused]
    store = SessionStore(open_state(home))
    prompt = 'Export @file:`my notes.md`, @file:config.yaml and @image:linked.md. Example `@file:example.md`'
    prompt += '\n``@file:example.md``\n@tool:"Example @file:example.md"'
    prompt += '\n```sh\n@file:example.md\n```'
    for chat in ("trip", "other"):
        store.create(SessionRecord(id=chat, source="desktop", model="m", started_at=1.0, cwd=str(project),
                                   profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                                   billing_provider="custom", billing_base_url="http://x"),
                     MessageRecord(role="user", content=prompt if chat == "trip" else "export",
                                   timestamp=1.0, uid=chat + "-first"))
    content = "\n".join(f'MEDIA:"{value}"' for value in values)
    content += "\n[Read my notes](./my%20notes.md)\n[config](./config.yaml)\n`[example](./unmentioned.md)`"
    store.append("trip", MessageRecord(role="assistant", content=content, timestamp=2.0, uid="delivery"))
    store.db.close()
    client = Client(home)
    try:
        items = client.ok("sessions.artifacts", {"session": "trip"})["items"]
        assert {i["value"] for i in items} == set(values)
        assert all(i["message"] == "delivery" for i in items)
        sources = {i["value"]: i["source"] for i in items}
        assert sources[str(picture)] == sources[str(foreign)] == "profile"
        assert sources[str(outside)] == sources["./delivered.md"] == "host"
        assert sources["./config.yaml"] is None
        params = {"session": "trip", "message": "delivery", "identity": "./delivered.md"}
        read = "sessions.read_artifact"
        assert client.ok(read, params)["data"] == "SGVsbG8="
        note = {**params, "identity": "reference:./my%20notes.md"}
        assert client.ok(read, note)["data"] == "Tm90ZXM="
        assert client.fails(read, {**note, "message": "trip-first"}) == "not_found"
        assert client.fails(read, {**note, "identity": "reference:./config.yaml"}) == "not_found"
        assert client.fails(read, {**note, "identity": "reference:./unmentioned.md"}) == "not_found"
        prompt_read = {**params, "message": "trip-first", "identity": "prompt:my notes.md"}
        assert client.ok(read, prompt_read)["data"] == "Tm90ZXM="
        stale_prompt = {**prompt_read, "source": {"token": "another-terminal"}}
        assert client.fails(read, stale_prompt) == "conflict"
        assert client.fails("sessions.download_artifact", {"delivery": stale_prompt}) == "conflict"
        for name in ("my", "config.yaml", "linked.md", "unmentioned.md", "example.md", "./delivered.md"):
            assert client.fails(read, {**prompt_read, "identity": "prompt:" + name}) == "not_found"
        assert client.fails(read, {**prompt_read, "session": "other", "message": "other-first"}) == "not_found"
        assert client.fails(read, {**params, "identity": "prompt:my notes.md"}) == "not_found"
        image = {**params, "identity": str(picture)}
        full = client.ok(read, image)
        assert full["mime"] == "image/png" and base64.b64decode(full["data"]) == picture.read_bytes()
        thumb = client.ok(read, {**image, "thumbnail": True})
        with Image.open(BytesIO(base64.b64decode(thumb["data"]))) as small:
            assert small.size == (384, 192)
            assert small.getpixel((0, 0)) == (255, 0, 0, 255)
        assert client.fails(read, {**params, "thumbnail": True}) == "not_found"
        assert client.fails(read, {**params, "session": "other"}) == "not_found"
        assert client.fails(read, {**params, "message": "trip-first"}) == "not_found"
        assert client.fails(read, {**params, "identity": str(large)}) == "invalid_params"
        download = "sessions.download_artifact"
        block = 1024 * 1024
        export = {"delivery": {**params, "identity": str(large), "source": "host"}}
        first = client.ok(download, export)
        assert first["size"] == 16 * block + 1
        assert base64.b64decode(first["data"]) == bytes(block)
        tail = {**export, "offset": 16 * block, "version": first["version"]}
        assert base64.b64decode(client.ok(download, tail)["data"]) == b"\0"
        assert client.fails(download, {**export, "offset": 1}) == "invalid_params"
        assert client.fails(download, {**export, "offset": -1}) == "invalid_params"
        assert client.fails(download, {**tail, "version": "stale"}) == "conflict"
        assert client.fails(download, {"delivery": {**params, "thumbnail": True}}) == "invalid_params"
        with large.open("r+b") as handle:
            handle.write(b"changed")
        assert client.fails(download, tail) == "conflict"
        with large.open("wb") as handle:
            handle.truncate(256 * block + 1)
        assert client.fails(download, export) == "invalid_params"
        for value in [*refused, "./unmentioned.md"]:
            assert client.fails(read, {**params, "identity": value}) == "not_found", value
            assert client.fails(download, {"delivery": {**params, "identity": value}}) == "not_found", value
        # A second client rewinds while the desktop still holds the previously issued identity.
        writer = SessionStore(open_state(home))
        try:
            assert writer.rewind("trip", "trip-first") == 2
        finally:
            writer.db.close()
        assert client.fails(read, params) == "not_found"
        assert client.fails(download, tail) == "not_found"
    finally:
        client.close()


def test_widget_turn_retains_the_source_and_rejects_unauthorized_proposals(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    home.mkdir()
    project.mkdir()
    (project / "my chart.html").write_text("<p>Chart</p>")
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="trip", source="desktop", model="m", started_at=1.0, cwd=str(project),
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x"),
                 MessageRecord(role="user", content="chart", timestamp=1.0, uid="start"))
    store.append("trip", MessageRecord(role="assistant", content='::preview{file="my chart.html"}',
                                      timestamp=2.0, uid="chart"))
    words = UserMessage.typed("Update the plot", widget="./my chart.html")
    row = wire.stored(words)
    assert row.display_kind == "hidden"
    store.append("trip", MessageRecord(role="user", content=row.content, api_content=row.api_content,
                                      display_kind=row.display_kind, display_metadata=codec.encode(words, row),
                                      timestamp=3.0, uid="answer"))
    store.db.close()
    client = Client(home)
    try:
        widget = {"identity": "./my chart.html", "message": "chart"}
        data = client.ok("sessions.read_artifact", {"session": "trip", **widget})
        assert base64.b64decode(data["data"]) == b"<p>Chart</p>"
        messages = client.ok("sessions.messages", {"session": "trip"})["messages"]
        assert messages[-1]["display_kind"] == "hidden" and messages[-1]["widget"] == "./my chart.html"
        assert messages[-1]["parts"][0]["text"] == "Update the plot"
        for change in ({"widget": {**widget, "message": "start"}}, {"widget": {**widget, "identity": "./other.html"}},
                       {"mode": "steer"}, {"text": "x" * 501}, {"instructions": "unsafe"}):
            assert client.fails("turn.send", {"session": "trip", "request": "attempt", "text": "change",
                                              "widget": widget, **change}) == "invalid_params"
    finally:
        client.close()


def test_staged_uploads_open_only_from_the_verified_chat_and_row(tmp_path: Path) -> None:
    client = Client(tmp_path)
    try:
        staged = client.ok("attachments.put", {"name": "meta.json", "mime": "application/json", "data": "e30="})
        assert staged["name"] == "attachment-meta.json"
        other = client.ok("attachments.put", {"name": "other", "mime": "text/plain", "data": "YQ=="})
    finally:
        client.close()
    upload = Upload(staged["id"], staged["name"], staged["mime"])
    words = UserMessage.typed("Review", uploads=(upload,))
    row = wire.stored(words)
    meta = codec.encode(words, row)
    store = SessionStore(open_state(tmp_path))
    store.create(SessionRecord(id="trip", source="desktop", model="m", started_at=1.0, cwd=None,
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x"),
                 MessageRecord(role="user", content=row.content, api_content=row.api_content, display_metadata=meta,
                               timestamp=1.0, uid="start"))
    store.append("trip", MessageRecord(role="user", content="changed", display_metadata=meta,
                                      timestamp=2.0, uid="edited"))
    store.db.close()
    client = Client(tmp_path)
    try:
        read = "sessions.read_artifact"
        params = {"session": "trip", "message": "start", "identity": "upload:" + upload.id}
        assert client.ok(read, params)["data"] == "e30="
        assert client.fails(read, {**params, "identity": "upload:" + other["id"]}) == "not_found"
        assert client.fails(read, {**params, "message": "edited"}) == "not_found"
        assert client.fails(read, {**params, "session": "wrong"}) == "not_found"
        path = tmp_path / "attachments" / upload.id / upload.name
        download = "sessions.download_artifact"
        assert client.ok(download, {"delivery": params})["data"] == "e30="
        path.write_bytes(b"[]")
        assert client.fails(read, params) == "not_found"
        assert client.fails(download, {"delivery": params}) == "not_found"
        path.write_bytes(b"{}")
        path.rename(path.parent / "original")
        path.symlink_to(path.parent / "meta.json")
        assert client.fails(read, params) == "not_found"
    finally:
        client.close()


@pytest.mark.platforms("posix")
def test_guest_deliveries_keep_their_terminal_across_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _context(tmp_path)
    host, guest = ctx.cwd, tmp_path / "sandbox"
    home = tmp_path / "hermes"
    output = home / "cache/generated/images/note.md"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"generated")
    (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
    (host / "log.md").write_bytes(b"host only")
    (guest / "log.md").write_bytes(b"guest")
    (guest / "plan.md").write_bytes(b"tool")
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="trip", source="desktop", model="m", started_at=1.0, cwd=str(host),
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x"),
                 MessageRecord(role="user", content="export", timestamp=1.0))
    store.append("trip", MessageRecord(role="assistant", content=f"MEDIA:./log.md\nMEDIA:{output}",
                                      timestamp=2.0, uid="delivery"))
    store.replace_active("trip", [MessageRecord(role="assistant", summary=True, timestamp=3.0,
                                                 content="summary")], "next", "[]")
    store.end("trip", "compression", 3.5)
    store.db.write(lambda conn: conn.execute("INSERT INTO sessions(id, source, started_at, parent_session_id, cwd)"
                                             " VALUES('next', 'desktop', 3.6, 'trip', ?)", (str(host),)))
    plan = str(guest / "plan.md")
    store.append("next", MessageRecord(role="tool", timestamp=4.0, tool_name="write_file", tool_call_id="a",
                                      content=json.dumps({"files_modified": [plan]}), uid="tool"))
    edited = "./owned.md"
    (host / "owned.md").write_bytes(b"host-private")
    (guest / "owned.md").write_bytes(b"guest-edit")
    text = json.dumps({"files_modified": [edited]})
    metadata = codec.tool_parts(Ending(Status.OK), None, text, (FileEdit(edited, 1, 0, False),))
    store.append("next", MessageRecord(role="tool", timestamp=5.0, tool_name="write_file", tool_call_id="b",
                                      content=text, uid="stored-edit", display_metadata=metadata))
    store.db.close()
    app = assembly.start(Home.at(home))
    try:
        call = Call(Connection(send=lambda _: None), app.services)
        monkeypatch.setattr(app.services.engine, "active_tools", lambda key: ctx.state if key == "trip" else None)
        tip = SessionId("next")
        params = methods.ReadArtifacts(session=tip)
        items = {item.value: item for item in artifacts(call, params).items}
        log = items["./log.md"]
        query = ReadArtifact(session=tip, message=log.message, identity=log.identity)
        assert base64.b64decode(read_artifact(call, query).data) == b"guest"
        download = DownloadArtifact(delivery=query)
        first = download_artifact(call, download)
        assert first.size == 5 and base64.b64decode(first.data) == b"guest"
        continuation = DownloadArtifact(delivery=query, offset=2, version=first.version)
        assert base64.b64decode(download_artifact(call, continuation).data) == b"est"
        (guest / "log.md").write_bytes(b"other")
        with pytest.raises(Fail, match="changed"):
            download_artifact(call, continuation)
        (guest / "log.md").write_bytes(b"guest")

        def delivered(item: Artifact) -> bytes:
            read = ReadArtifact(session=tip, message=item.message, identity=item.identity, source=item.source)
            return base64.b64decode(read_artifact(call, read).data)

        assert log.source == items[plan].source and isinstance(log.source, TerminalSource)
        assert delivered(items[plan]) == b"tool"
        assert delivered(items[edited]) == b"guest-edit"
        assert delivered(items[str(output)]) == b"generated"
        _mount(ctx, guest)
        with pytest.raises(Fail):
            delivered(log)
        refreshed = next(item for item in artifacts(call, params).items if item.value == "./log.md")
        assert delivered(refreshed) == b"guest"
        (home / "config.yaml").write_text("terminal:\n  backend: local\n")
        with pytest.raises(Fail):
            delivered(refreshed)
        ctx.state.extra.clear()
        with pytest.raises(Fail):
            delivered(refreshed)
        assert delivered(items[str(output)]) == b"generated"
        local = next(item for item in artifacts(call, params).items if item.value == "./log.md")
        assert local.source == "host" and delivered(local) == b"host only"
        with pytest.raises(Fail):
            download_artifact(call, continuation)
        # A fresh list and even a legacy read without a source claim must
        # respect the guest edit's stored provenance after switching to local.
        protected = next(item for item in artifacts(call, params).items if item.value == edited)
        with pytest.raises(Fail):
            read_artifact(call, ReadArtifact(session=tip, message=protected.message, identity=protected.identity))
        assert isinstance(protected.source, TerminalSource)
        with pytest.raises(Fail):
            delivered(protected)
        (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        with pytest.raises(Fail):
            read_artifact(call, query)
        _mount(ctx, guest)
        with pytest.raises(Fail, match="terminal changed"):
            delivered(local)
    finally:
        app.close()


def test_passive_library_uses_the_named_history_and_never_inherits_the_serving_terminal(tmp_path: Path) -> None:
    home = tmp_path / "hermes"
    project = tmp_path / "workspace"
    project.mkdir()
    (project / "private.md").write_bytes(b"host only")
    peer = home / "profiles/scout"
    home.mkdir()
    client = Client(home)
    try:
        client.ok("profiles.create", {"name": "scout"})
        query = {"session": "trip", "profile": "scout"}
        empty = set(peer.iterdir())
        assert client.fails("sessions.artifacts", query) == "not_found"
        assert set(peer.iterdir()) == empty
        for root in (home, peer):
            output = root / "cache/generated/photo.md"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(root.name.encode())
            alias = output.with_name("alias.md")
            alias.symlink_to(project / "private.md")
            store = SessionStore(open_state(root))
            store.create(SessionRecord(id="trip", source="desktop", model="m", started_at=1.0, cwd=str(project),
                                       profile_name=root.name, user_id=None, system_prompt="p", tool_surface="[]",
                                       billing_provider="custom", billing_base_url="http://x"),
                         MessageRecord(role="user", content="draw", timestamp=1.0))
            store.append("trip", MessageRecord(role="assistant", timestamp=2.0, uid="same",
                                              content=f"MEDIA:{output}\nMEDIA:{alias}\nMEDIA:./private.md"))
            store.db.close()
        (peer / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        before = {path: path.read_bytes() for path in peer.rglob("*") if path.is_file()}
        rows = {row["label"]: row for row in client.ok("sessions.artifacts", query)["items"]}
        assert rows["private.md"]["source"] == {"token": "unavailable"}
        local = client.ok("sessions.artifacts", {"session": "trip"})["items"]
        assert next(row for row in local if row["label"] == "private.md")["source"] == "host"

        def photo(name: str) -> dict[str, object]:
            item = rows[name]
            return {**query, "message": item["message"], "identity": item["identity"], "source": item["source"]}

        read = "sessions.read_artifact"
        assert base64.b64decode(client.ok(read, photo("photo.md"))["data"]) == b"scout"
        download = "sessions.download_artifact"
        assert base64.b64decode(client.ok(download, {"delivery": photo("photo.md")})["data"]) == b"scout"
        assert client.fails(download, {"delivery": photo("alias.md")}) == "not_found"
        assert client.fails(download, {"delivery": {**photo("photo.md"), "profile": "default"}}) == "not_found"
        assert client.fails(read, {**photo("photo.md"), "profile": "default"}) == "not_found"
        assert client.fails(read, photo("alias.md")) == "not_found"
        assert client.fails(read, photo("private.md")) == "not_found"
        for profile, code in [("missing", "not_found"), ("../scout", "invalid_params")]:
            assert client.fails(read, {**photo("photo.md"), "profile": profile}) == code
            assert client.fails("sessions.artifacts", {**query, "profile": profile}) == code
        after = {path: path.read_bytes() for path in peer.rglob("*") if path.is_file()}
        # SQLite can acquire a read lock in WAL mode even on a mode=ro connection.
        assert after.keys() - before.keys() <= {peer / "state.db-shm", peer / "state.db-wal"}
        assert not after.get(peer / "state.db-wal")
        assert {path: after[path] for path in before} == before

        (peer / "config.yaml").write_text("terminal:\n  backend: local\n")
        rows = {row["label"]: row for row in client.ok("sessions.artifacts", query)["items"]}
        local_preview = photo("private.md")
        assert local_preview["source"] == "host"
        assert base64.b64decode(client.ok(read, local_preview)["data"]) == b"host only"
        (peer / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        assert client.fails(read, local_preview) == "conflict"
    finally:
        client.close()


def test_attachment_preview_requires_the_completed_upload_in_the_owning_profile(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    Image.new("RGB", (1200, 600), "blue").save(photo)
    original = photo.read_bytes()
    home, peer = tmp_path / "owner", tmp_path / "peer"
    home.mkdir()
    peer.mkdir()
    owner = Client(home)
    other = Client(peer)
    method = "attachments.preview"
    try:
        receipt = owner.ok("attachments.add_path", {"path": str(photo)})
        request = {"attachment": receipt}
        photo.write_bytes(b"other file")
        assert base64.b64decode(owner.ok(method, request)["data"]) == original
        thumbnail = owner.ok(method, {**request, "thumbnail": True})
        with Image.open(BytesIO(base64.b64decode(thumbnail["data"]))) as image:
            assert image.size == (384, 192)
        assert other.fails(method, request) == "not_found"
        for change in ({"id": "a" * 32}, {"name": "other.png"}, {"size": 1}, {"mime": "text/plain"}):
            assert owner.fails(method, {"attachment": {**receipt, **change}}) == "not_found"
        folder = home / "attachments" / receipt["id"]
        upload = folder / photo.name
        record = folder / "meta.json"
        detached = tmp_path / "removed.json"
        record.rename(detached)
        assert owner.fails(method, request) == "not_found"
        record.symlink_to(detached)
        assert owner.fails(method, request) == "not_found"
        record.unlink()
        detached.rename(record)
        upload.write_bytes(b"short")
        assert owner.fails(method, request) == "not_found"
        upload.unlink()
        assert owner.fails(method, request) == "not_found"
        photo.write_bytes(original)
        upload.symlink_to(photo)
        assert owner.fails(method, request) == "not_found"
    finally:
        other.close()
        owner.close()


@pytest.mark.parametrize("source", ["path", "bytes"])
def test_draft_and_send_reject_an_in_place_edit_of_identical_length(tmp_path: Path, source: str) -> None:
    block = 1 << 20
    original = b"a" * block + b"tail"
    device = tmp_path / "report.txt"
    device.write_bytes(original)
    client = Client(tmp_path)
    try:
        if source == "path":
            file = client.ok("attachments.add_path", {"path": str(device)})
        else:
            file = client.ok("attachments.put", {"name": device.name, "mime": "text/plain",
                                                 "data": base64.b64encode(original).decode()})
        folder = tmp_path / "attachments" / file["id"]
        upload = folder / device.name
        preview = "attachments.preview"
        request = {"attachment": file}
        send = {"session": "unexpected", "request": "read", "text": "look", "attachments": [file["id"]],
                "create": {"source": "desktop"}}
        for index in (0, block, len(original) - 1):
            with upload.open("r+b") as changed:
                changed.seek(index)
                changed.write(b"!")
            assert client.fails(preview, request) == "not_found"
            assert client.fails("turn.send", send) == "not_found"
            upload.write_bytes(original)
        record = folder / "meta.json"
        receipt = json.loads(record.read_text())
        assert len(receipt["block_sha256"]) == 2
        for malformed in ([], ["a" * 64], ["?" * 64, "0" * 64], None):
            record.write_text(json.dumps({**receipt, "block_sha256": malformed}))
            assert client.fails(preview, request) == "not_found"
            assert client.fails("turn.send", send) == "not_found"
        # Older uploads have only these three fields and must remain usable.
        legacy = {key: file[key] for key in ("name", "mime", "size")}
        record.write_text(json.dumps(legacy))
        assert base64.b64decode(client.ok(preview, request)["data"]) == original
        assert client.ok("turn.send", send)["status"] == "started"
        assert json.loads(record.read_text()) == legacy
    finally:
        client.close()


def test_queue_rechecks_the_attachment_after_the_previous_turn(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3
    import threading
    from contextlib import closing

    from tests.e2e import fake_provider

    started, release = threading.Event(), threading.Event()
    original = fake_provider.Script.next_step

    def hold(script, body):
        step, number = original(script, body)
        if number == 1:
            started.set()
            assert release.wait(30)
        return step, number

    monkeypatch.setattr(fake_provider.Script, "next_step", hold)
    log = tmp_path / "requests"
    server = fake_provider.serve([{"text": "first reply"}, {"text": "unexpected second request"}], log)
    try:
        (tmp_path / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: local-model\n  api_key: test\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        key = {"session": "busy"}
        with closing(Client(tmp_path)) as client:
            upload = client.ok("attachments.put", {"name": "a.txt", "mime": "text/plain", "data": "YQ=="})
            client.ok("turn.send", {**key, "request": "first", "text": "hello", "create": {"source": "desktop"}})
            try:
                assert started.wait(20)
                receipt = client.ok("turn.send", {**key, "request": "second", "text": "read these notes",
                                                 "mode": "queue", "attachments": [upload["id"]]})
                assert receipt["status"] == "queued"
                (tmp_path / "attachments" / upload["id"] / "a.txt").write_bytes(b"!")
            finally:
                release.set()
            with closing(sqlite3.connect(tmp_path / "state.db")) as db:
                def outcome():
                    return db.execute("SELECT outcome FROM session_admissions WHERE request_id='second'").fetchone()

                rows = client.until("sessions.messages", lambda _: outcome()[0] is not None, key)
                assert outcome() == ("failed",)
                assert [message["role"] for message in rows["messages"]] == ["user", "assistant"]
        calls = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        assert len([body for body in calls if body.get("tools")]) == 1
    finally:
        release.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("size", [0, 1, 1 << 20, (1 << 20) + 19])
def test_verified_staged_download_reads_only_approved_blocks(tmp_path: Path, size: int) -> None:
    from hermes.rpc.artifact_files import download, staged
    from hermes.rpc.handlers.attachments import Attachments
    from hermes.rpc.types import AttachmentPart, MessageId

    home = Home.at(tmp_path)
    data = bytes(range(251)) * (size // 251) + bytes(range(size % 251))
    receipt = Attachments(home).put("report.txt", "text/plain", data)
    part = AttachmentPart(attachment=receipt.id, name=receipt.name, mime=receipt.mime)
    delivery = staged(home, part)
    origin = ReadArtifact(session=SessionId("chat"), message=MessageId("first"), identity="upload:" + receipt.id)
    first = download(delivery, DownloadArtifact(delivery=origin))
    assert first.size == size
    assert base64.b64decode(first.data) == data[:1 << 20]
    if size > 1 << 20:
        partial = download(delivery, DownloadArtifact(delivery=origin, offset=17, version=first.version))
        assert base64.b64decode(partial.data) == data[17:17 + (1 << 20)]
        path = tmp_path / "attachments" / receipt.id / receipt.name
        with path.open("r+b") as target:
            target.seek(size - 1)
            target.write(b"!")
        with pytest.raises(PermissionError):
            download(delivery, DownloadArtifact(delivery=origin, offset=1 << 20, version=first.version))


def test_accepted_receipts_are_always_bounded_and_readable(tmp_path: Path) -> None:
    from hermes.rpc.handlers.attachments import Attachments

    store = Attachments(Home.at(tmp_path))
    with pytest.raises(Fail):
        store.put("notes.txt", "x" * 9000, b"x")
    upload = store.put("📕" * 190, "text/plain", b"data")
    assert store.resolve((upload.id,)) == (upload,)
    assert store.file(upload.id).read_bytes() == b"data"


def test_a_selection_that_grows_during_copy_leaves_no_unpublished_bytes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.rpc.handlers import attachments

    home = Home.at(tmp_path)
    source = tmp_path / "report.txt"
    source.write_bytes(b"one")
    create = attachments.Attachments._publish

    def grow(self, name, mime, stream):
        source.write_bytes(b"unexpected increase")
        return create(self, name, mime, stream)

    monkeypatch.setattr(attachments, "MAX_BYTES", 8)
    monkeypatch.setattr(attachments.Attachments, "_publish", grow)
    with pytest.raises(Fail):
        attachments.Attachments(home).add_path(str(source))
    assert not any(path.is_file() for path in (tmp_path / "attachments").rglob("*"))
