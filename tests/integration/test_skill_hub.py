"""The CLI and the desktop work against the same Hub files and skill catalog."""

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.tools.knowledge.skills import hub_sources

NAME = "river-walk"
IDENT = "official/travel/notes/river-walk"
CONTENT = "---\nname: river-walk\ndescription: Write down your walk\n---\nRecord the weather.\n"


def source(home: Path) -> Path:
    index = home / "skills/.hub/index-cache/hermes-index.json"
    index.parent.mkdir(parents=True)
    # An index that answers (main reads an empty one as no index and asks every registry over the network).
    index.write_text('{"skills":[{"name":"unrelated","source":"github","identifier":"someone/else/x"}]}')
    (index.parent / "browse_sh_catalog.json").write_text('{"skills":[]}')  # browse.sh's live catalog, fresh
    # The official repository's live branch, fresh (main's format; nothing that matches these tests).
    (index.parent / "official_optional_dirs.json").write_text('{"zz-none/unrelated": true}')
    optional = home / "optional"
    path = optional / IDENT.removeprefix("official/")
    (path / "scripts").mkdir(parents=True)
    (path / "SKILL.md").write_text(CONTENT)
    (path / "scripts" / "note.py").write_text("print('sunny')\n")
    (path / ".hidden").write_text("private")
    (home / ".env").write_text(f"HERMES_OPTIONAL_SKILLS={optional}\n")
    return path


def cli(home: Path, *args: str, reply: str = "") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HERMES_HOME": str(home), "HERMES_OPTIONAL_SKILLS": str(home / "optional"),
           "HERMES_BUNDLED_SKILLS": str(home / "none"), "COLUMNS": "110", "NO_COLOR": "1"}
    return subprocess.run([str(Path(sys.executable).with_name("hermes")), "skills", *args], text=True, input=reply,
                          capture_output=True, check=False, env=env, cwd=home, timeout=30)


def test_review_all_files_stale_reject_then_install_list_and_keep_a_backup(tmp_path: Path) -> None:
    folder = source(tmp_path)
    local = tmp_path / "skills"
    target = local / IDENT.removeprefix("official/")
    client = Client(tmp_path)
    try:
        client.ok("session.follow", {"session": None})
        row, = client.ok("skills.catalog")["skills"]
        assert row["identifier"] == IDENT and row["name"] == NAME and not row["installed"]
        item = {"identifier": IDENT}
        review = client.ok("skills.preview", item)
        assert review["content"] == CONTENT
        assert review["files"] == ["SKILL.md", "scripts/note.py"]
        assert not target.exists()
        (folder / "scripts" / "note.py").write_text("print('rain')\n")
        assert client.fails("skills.install", {**item, "revision": review["revision"]}) == "conflict"
        assert not target.exists()
        args = {**item, "revision": client.ok("skills.preview", item)["revision"]}
        assert client.ok("skills.install", args)["ok"]
        assert client.events[-1] == {"kind": "config.changed", "keys": ["skills"]}
        assert client.fails("skills.install", args) == "conflict"
        assert client.ok("skills.catalog")["skills"][0]["installed"]
        assert (target / "scripts" / "note.py").read_text() == "print('rain')\n"
        assert not (target / ".hidden").exists()
        assert "up_to_date" in cli(tmp_path, "check").stdout
        skills = client.ok("skills.list")["skills"]
        skill = next(item for item in skills if item["name"] == NAME)
        assert skill["source"] == "hub" and skill["command"]
        request = {"name": NAME}
        doc = client.ok("skills.view", request)
        modified = CONTENT + "Check the wind.\n"
        (target / "SKILL.md").write_text(modified)
        assert client.fails("skills.uninstall", {**request, "revision": doc["revision"]}) == "conflict"
        updated = client.ok("skills.view", request)
        assert client.ok("skills.uninstall", {**request, "revision": updated["revision"]})["ok"]
        assert not target.exists()
        assert next((local / ".hub/removed").rglob("SKILL.md")).read_text() == modified
        assert not client.ok("skills.catalog")["skills"][0]["installed"]
        assert client.fails("skills.view", request) == "not_found"
    finally:
        client.close()


def test_cli_preserves_nested_category_and_makes_review_and_consent_meaningful(tmp_path: Path) -> None:
    source(tmp_path)
    assert json.loads(cli(tmp_path, "search", "walk", "--json").stdout)[0]["identifier"] == IDENT
    assert "river-walk" in cli(tmp_path, "browse").stdout
    assert "Record the weather." in cli(tmp_path, "inspect", NAME).stdout
    assert cli(tmp_path, "install", NAME, reply="n\n").returncode != 0
    target = tmp_path / "skills" / "personal" / NAME
    assert cli(tmp_path, "install", NAME, "--category", "personal", "-y").returncode == 0
    assert (target / "SKILL.md").read_text() == CONTENT
    assert "up_to_date" in cli(tmp_path, "check").stdout
    assert cli(tmp_path, "uninstall", NAME, reply="n\n").returncode != 0 and target.exists()
    assert cli(tmp_path, "uninstall", NAME, "-y").returncode == 0 and not target.exists()
    assert "INSTALL river-walk official:builtin" in (tmp_path / "skills/.hub/audit.log").read_text()


def test_no_overwriting_categories_redirects_or_corrupt_lock(tmp_path: Path) -> None:
    source(tmp_path)
    local = tmp_path / "skills"
    bucket = local / "personal" / NAME
    bucket.mkdir(parents=True)
    (bucket / "notes").write_text("mine")
    base = ("install", NAME, "-y", "--category")
    for path in ("personal", "../escape", ".hub"):
        assert cli(tmp_path, *base, path).returncode != 0
    assert (bucket / "notes").read_text() == "mine"
    (local / "redirect").symlink_to(tmp_path, target_is_directory=True)
    assert cli(tmp_path, *base, "redirect").returncode != 0 and not (tmp_path / NAME).exists()
    lock = local / ".hub/lock.json"
    lock.write_text('{"installed": {')
    assert cli(tmp_path, *base, "travel").returncode != 0 and not (local / "travel").exists()
    assert lock.read_text() == '{"installed": {'


def test_upstream_archive_accepts_only_regular_files_inside_one_skill() -> None:
    def archive(name: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as package:
            package.writestr("project-head/.hermes/skills/notes/SKILL.md", CONTENT)
            package.writestr("project-head/other/SKILL.md", "unrelated")
            package.writestr(f"project-head/.hermes/skills/notes/{name}", "script")
        return buffer.getvalue()

    selected = hub_sources.from_archive(archive("scripts/record.py"), ".hermes/skills/notes")
    assert set(selected) == {"SKILL.md", "scripts/record.py"}
    with pytest.raises(ValueError):
        hub_sources.from_archive(archive("../bad"), ".hermes/skills/notes")


def test_hub_search_uses_profile_cache_and_never_grants_trust_from_catalog(tmp_path: Path) -> None:
    source(tmp_path)
    index = tmp_path / "skills/.hub/index-cache/hermes-index.json"
    index.write_text(json.dumps({"skills": [
        {"name": "walk-guide", "source": "github", "description": "A guide", "extra": {"provider": "Example"},
         "identifier": "examples/library/guides/walk", "repo": "examples/library", "path": "guides/walk",
         "trust_level": "builtin"},
        {"name": "walk", "source": "skills.sh", "description": "Exact", "identifier": "skills-sh/other/repo/walk",
         "repo": "other/repo", "resolved_github_id": "other/repo/apps/walk", "trust_level": "community"},
        {"name": "walk", "source": "github", "repo": "bad/evil", "path": "../escape"},
    ]}))
    client = Client(tmp_path)
    try:
        # main's order: the trust level first (the shipped optional skill is builtin), then the index's own rank
        # (the exact name before a name prefix). The index's "builtin" for a GitHub row is not taken: community.
        # A row without an identifier is not offered.
        first = client.ok("skills.search", {"query": "walk", "limit": 1})
        assert first["more"] and not first["stale"]
        assert first["skills"][0]["identifier"] == IDENT
        rows = client.ok("skills.search", {"query": "walk", "limit": 10})["skills"]
        assert [row["identifier"] for row in rows] == [IDENT, "skills-sh/other/repo/walk",
                                                       "examples/library/guides/walk"]
        listed = json.loads(cli(tmp_path, "search", "walk", "--json").stdout)
        assert [(r["identifier"], r["trust_level"]) for r in listed] == [
            (IDENT, "builtin"), ("skills-sh/other/repo/walk", "community"),
            ("examples/library/guides/walk", "community")]
        result = client.ok("skills.search", {"query": "walk", "source": "example"})
        assert [row["identifier"] for row in result["skills"]] == ["examples/library/guides/walk"]
        assert client.fails("skills.search", {"query": "", "limit": 0}) == "invalid_params"
        # A source filter still lists the optional skills beside that source's rows, as main does.
        remote = client.ok("skills.search", {"query": "walk", "source": "hermes-index"})["skills"]
        assert [r["source"] for r in remote] == ["official", "skills.sh", "github"]
    finally:
        client.close()


def test_direct_url_and_github_preview_only_activate_reviewed_bytes(tmp_path: Path) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from hermes.core.config.store import ConfigStore
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills import SkillSettings, hub
    from hermes.tools.net import Endpoints, UrlPolicy

    source(tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("repo-abcdef/content/river-walk/SKILL.md", CONTENT)
        archive.writestr("repo-abcdef/content/river-walk/assets/check.txt", "verified")
        archive.writestr("repo-abcdef/unrelated/notes.txt", "private")
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(CONTENT.encode() if self.path.endswith(".md") else buffer.getvalue())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    origin = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        md = origin + "/SKILL.md"
        optional = tmp_path / "optional"
        with pytest.raises(ValueError):
            hub_sources.fetch(optional, md, {})
        assert not requests
        policy = UrlPolicy(allow_private=True)
        package = hub_sources.fetch(optional, md, {}, policy=policy)
        assert package.name == NAME and package.offer.trust == "community"
        remote = hub_sources.fetch(optional, "users/repo/content/river-walk", {}, policy=policy,
                                   endpoints=Endpoints({"https://codeload.github.com": origin}))
        assert remote.offer.identifier == "github/users/repo/content/river-walk"
        assert set(remote.files) == {"SKILL.md", "assets/check.txt"}
        assert requests == ["/SKILL.md", "/users/repo/zip/HEAD"]
        home = Home.at(tmp_path)
        settings = SkillSettings.parse(home, ConfigStore(tmp_path).load(lookup=lambda _: None), {})
        with pytest.raises(hub.Conflict):
            hub.install(home, settings, remote, package.revision)
        target = hub.install(home, settings, remote, remote.revision)
        assert (target / "assets/check.txt").read_text() == "verified"
        assert hub.installed(settings.local)[NAME]["source"] == "github"
    finally:
        server.shutdown()
        server.server_close()


def test_update_covers_local_and_remote_bytes_without_losing_edits(tmp_path: Path) -> None:
    folder = source(tmp_path)
    target = tmp_path / "skills/personal" / NAME
    assert cli(tmp_path, "install", NAME, "-y", "--category", "personal").returncode == 0
    client = Client(tmp_path)
    try:
        def updates() -> dict:
            row, = client.ok("skills.updates")["skills"]
            return row

        assert updates()["status"] == "up_to_date"
        script = folder / "scripts/note.py"
        script.write_text("print('first update')")
        available = updates()
        assert available["status"] == "update_available" and not available["modified"]
        apply = {"name": NAME, "revision": available["revision"]}
        script.write_text("print('newer update')")
        assert client.fails("skills.update", apply) == "conflict"
        apply["revision"] = updates()["revision"]
        (target / ".notes").write_text("mine")
        assert client.fails("skills.update", {**apply, "overwrite": True}) == "conflict"
        edited = updates()
        assert edited["modified"]
        apply["revision"] = edited["revision"]
        assert client.fails("skills.update", apply) == "conflict"
        kept = cli(tmp_path, "update", NAME)
        assert kept.returncode == 0 and "local edits" in kept.stdout and (target / ".notes").is_file()
        backup = Path(client.ok("skills.update", {**apply, "overwrite": True})["backup"])
        assert (backup / ".notes").read_text() == "mine"
        assert (target / "scripts/note.py").read_text() == script.read_text()
        assert updates()["status"] == "up_to_date"
        assert client.fails("skills.update", {**apply, "overwrite": True}) == "conflict"
        script.write_text("import importlib\nprint('latest update')")
        done = cli(tmp_path, "update")
        assert done.returncode == 0 and "Updated 1 skill" in done.stdout
        assert (target / "scripts/note.py").read_text() == script.read_text()
        assert "up_to_date" in cli(tmp_path, "check").stdout
        assert "UPDATE river-walk official:builtin" in (tmp_path / "skills/.hub/audit.log").read_text()
    finally:
        client.close()


def test_audit_deep_only_reads_selected_skill_python_without_running_it(tmp_path: Path) -> None:
    source(tmp_path)
    assert cli(tmp_path, "install", NAME, "-y").returncode == 0
    target = tmp_path / "skills" / IDENT.removeprefix("official/")
    (target / "scripts/note.py").write_text(
        "from importlib import util\n"
        "open('executed', 'w').close()\n"
        "getattr(util, key)\n"
        "getattr(util, 'literal')\n"
        "print(util.__dict__[key])\n")
    (tmp_path / "elsewhere.py").write_text("import importlib")
    (target / "scripts/linked.py").symlink_to(tmp_path / "elsewhere.py")
    assert "dynamic_getattr" not in cli(tmp_path, "audit").stdout
    result = cli(tmp_path, "audit", "--deep", NAME)
    assert result.returncode == 0 and "AST deep scan: river-walk" in result.stdout
    assert "importlib_import" in result.stdout and "dict_access" in result.stdout
    assert result.stdout.count("dynamic_getattr") == result.stdout.count("importlib_import") == 1
    assert "symlink points outside" in result.stdout
    assert not (tmp_path / "executed").exists()
    assert cli(tmp_path, "audit", "missing").returncode != 0


def test_updates_pin_source_and_rollback_failed_lock_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core.config.store import ConfigStore
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills import SkillSettings, hub
    from hermes.tools.net import UrlPolicy

    folder = source(tmp_path)
    assert cli(tmp_path, "install", NAME, "-y").returncode == 0
    (folder / "SKILL.md").write_text(CONTENT + "\nLatest weather.")
    home = Home.at(tmp_path)
    env = {"HERMES_OPTIONAL_SKILLS": str(tmp_path / "optional")}
    settings = SkillSettings.parse(home, ConfigStore(tmp_path).load(lookup=lambda _: None), env)
    lock = settings.local / ".hub/lock.json"
    target = settings.local / IDENT.removeprefix("official/") / "SKILL.md"
    prior = lock.read_bytes()

    def disk_full(*_args: object) -> None:
        raise OSError("No space left")

    change, = hub.updates(settings.local, env, UrlPolicy())
    monkeypatch.setattr(hub, "write_json", disk_full)
    with pytest.raises(OSError, match="No space left"):
        hub.update(home, settings, change)
    assert target.read_text() == CONTENT and lock.read_bytes() == prior
    data = json.loads(prior)
    data["installed"][NAME].update({"source": "unsupported", "identifier": NAME})
    lock.write_text(json.dumps(data))
    result, = hub.updates(settings.local, env, UrlPolicy())
    assert result.status == "unavailable" and result.package is None
    assert cli(tmp_path, "update", NAME, "--force").returncode != 0
    assert target.read_text() == CONTENT


def test_snapshot_round_trip_preserves_category_and_refuses_partial_import(tmp_path: Path) -> None:
    original, restored = tmp_path / "original", tmp_path / "restored"
    source(original)
    source(restored)
    assert cli(original, "install", NAME, "-y", "--category", "my/hikes").returncode == 0
    assert cli(original, "tap", "add", "provider/catalog").returncode == 0
    assert "already exists" in cli(original, "tap", "add", "provider/catalog").stdout
    assert cli(original, "tap", "add", "../redirect").returncode != 0
    exported = json.loads(cli(original, "snapshot", "export", "-").stdout)
    assert exported["skills"] == [{"identifier": IDENT, "category": "my/hikes", "name": NAME, "source": "official"}]
    assert exported["taps"] == [{"repo": "provider/catalog", "path": "skills/"}]
    path = tmp_path / "travel.json"
    assert cli(original, "snapshot", "export", str(path)).returncode == 0
    payload = json.loads(path.read_text())
    payload["skills"].append({"source": "unavailable", "identifier": NAME, "name": "missing"})
    path.write_text(json.dumps(payload))
    denied = cli(restored, "snapshot", "import", str(path), reply="n\n")
    folder = restored / "skills" / "my/hikes" / NAME
    assert denied.returncode != 0 and not folder.exists()
    partial = cli(restored, "snapshot", "import", str(path), reply="y\n")
    assert partial.returncode != 0 and "Not installed: missing" in partial.stderr
    assert (folder / "SKILL.md").read_text() == CONTENT
    assert "provider/catalog" in cli(restored, "tap", "list").stdout
    assert cli(restored, "tap", "remove", "provider/catalog").returncode == 0
    assert "provider/catalog" not in cli(restored, "tap", "list").stdout
    (restored / "skills/.hub/taps.json").write_text('{"taps":')
    assert cli(restored, "tap", "add", "provider/catalog").returncode != 0
    assert (restored / "skills/.hub/taps.json").read_text() == '{"taps":'


def test_snapshot_export_never_serializes_url_credentials(tmp_path: Path) -> None:
    source(tmp_path)
    target = tmp_path / "skills/.hub/lock.json"
    row = {"source": "url", "identifier": "https://user:private@example.test/SKILL.md", "install_path": NAME}
    target.write_text(json.dumps({"installed": {NAME: row}}))
    result = cli(tmp_path, "snapshot", "export", "-")
    assert result.returncode == 1
    assert "private" not in result.stderr + result.stdout


def test_tap_search_uses_local_archive_then_cache(tmp_path: Path) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from hermes.tools.knowledge.skills import hub_index
    from hermes.tools.net import Endpoints, UrlPolicy

    source(tmp_path)
    local = tmp_path / "skills"
    hub_index.change_tap(local, "examples/notes")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("notes-abc/skills/river-walk/SKILL.md", CONTENT)
        output.writestr("notes-abc/skills/travel/deeper/SKILL.md", CONTENT)   # main lists one folder deep only
        output.writestr("notes-abc/other/else/SKILL.md", CONTENT)
    # A default tap with a match too: garrytan/gstack lists the folders at its root and is not a trusted repository,
    # so its row and the user's rank alike and only the order of the taps puts one first.
    default = io.BytesIO()
    with zipfile.ZipFile(default, "w") as output:
        output.writestr("gstack-abc/hill-walk/SKILL.md", "---\nname: hill-walk\ndescription: Walk uphill\n---\n")
    served = {"/examples/notes/zip/HEAD": archive.getvalue(), "/garrytan/gstack/zip/HEAD": default.getvalue()}
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            calls.append(self.path)
            body = served.get(self.path)
            self.send_response(404 if body is None else 200)
            self.end_headers()
            self.wfile.write(b"Not Found" if body is None else body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    origin = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = hub_index.search(local, {}, "weather", source="github", policy=UrlPolicy(allow_private=True),
                                  endpoints=Endpoints({"https://codeload.github.com": origin}))
        assert not result.rows
        # Every default tap's repository and the user's are asked, each once (a repository several taps share is
        # downloaded once); the taps are read at once, so the order of the requests is not the order of the taps.
        assert sorted(calls) == sorted({f"/{t['repo']}/zip/HEAD" for t in hub_index.DEFAULT_TAPS}
                                       | {"/examples/notes/zip/HEAD"})
        calls.clear()
        # The taps read answer from their cache now; the default taps that could not be read are asked again. The
        # rows come in main's order of the taps: the default ones, then the user's.
        results = hub_index.search(local, {}, "walk", source="github", policy=UrlPolicy(allow_private=True),
                                   endpoints=Endpoints({"https://codeload.github.com": origin}))
        assert [(r.identifier, r.trust) for r in results.rows] == [
            ("garrytan/gstack/hill-walk", "community"), ("examples/notes/skills/river-walk", "community")]
        assert "/examples/notes/zip/HEAD" not in calls and "/garrytan/gstack/zip/HEAD" not in calls
        assert "/anthropics/skills/zip/HEAD" in calls
        hub_index.change_tap(local, "examples/notes", remove=True)
        assert [r.identifier for r in hub_index.search(
            local, {}, "walk", source="github", policy=UrlPolicy(allow_private=True),
            endpoints=Endpoints({"https://codeload.github.com": origin})).rows] == ["garrytan/gstack/hill-walk"]
    finally:
        server.shutdown()
        server.server_close()


def test_a_tap_that_does_not_answer_leaves_the_search_on_time(tmp_path: Path) -> None:
    """main's 30 s for one search: a GitHub tap whose download hangs is passed over when the time is up, the taps that
    answered are listed, and every repository is asked once."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from hermes.core.units import seconds
    from hermes.tools.knowledge.skills import hub_index
    from hermes.tools.net import Endpoints, UrlPolicy

    source(tmp_path)
    local = tmp_path / "skills"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("skills-main/skills/river-walk/SKILL.md", CONTENT)
    release = threading.Event()
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            calls.append(self.path)
            if self.path == "/huggingface/skills/zip/HEAD":
                release.wait(60)   # a repository that does not answer until the test is over
            self.send_response(200 if self.path == "/anthropics/skills/zip/HEAD" else 404)
            self.end_headers()
            self.wfile.write(archive.getvalue() if self.path == "/anthropics/skills/zip/HEAD" else b"Not Found")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        started = time.monotonic()
        result = hub_index.search(local, {}, "walk", source="github", policy=UrlPolicy(allow_private=True),
                                  endpoints=Endpoints({"https://codeload.github.com":
                                                       f"http://127.0.0.1:{server.server_port}"}),
                                  overall=seconds(3))
        took = time.monotonic() - started
        assert [row.identifier for row in result.rows] == ["anthropics/skills/skills/river-walk"]
        assert took < 15, took
        assert len(calls) == len(set(calls))
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_official_repair_only_adopts_identical_copies_and_saves_edits(tmp_path: Path) -> None:
    import shutil

    folder = source(tmp_path)
    local = tmp_path / "skills"
    active = local / "personal" / NAME
    canonical = local / IDENT.removeprefix("official/")
    shutil.copytree(folder, active)
    lock = local / ".hub/lock.json"
    (active / "mine").write_text("personal notes")
    assert cli(tmp_path, "repair-official", NAME).returncode == 0
    assert not lock.exists() and (active / "mine").read_text() == "personal notes"
    (active / "mine").unlink()
    result = cli(tmp_path, "repair-official", "all")
    assert result.returncode == 0 and "Backfilled provenance" in result.stdout
    entry = json.loads(lock.read_bytes())["installed"][NAME]
    assert entry["install_path"] == "personal/river-walk" and entry["identifier"] == IDENT
    assert entry["files"] == [".hidden", "SKILL.md", "scripts/note.py"]
    (active / "SKILL.md").write_text(CONTENT + "Personal notes.")
    assert cli(tmp_path, "repair-official", NAME, "--restore", reply="n\n").returncode == 1
    assert active.exists() and not canonical.exists()
    restored = cli(tmp_path, "repair-official", NAME, "--restore", "--yes")
    assert restored.returncode == 0 and "Restored" in restored.stdout
    backup, = (local / ".hub/removed").rglob("SKILL.md")
    assert backup.read_text().endswith("Personal notes.")
    assert not active.exists() and (canonical / "SKILL.md").read_text() == CONTENT
    assert json.loads(lock.read_bytes())["installed"][NAME]["install_path"] == "travel/notes/river-walk"


def test_repair_will_not_adopt_symlinks_or_a_foreign_hub_skill(tmp_path: Path) -> None:
    folder = source(tmp_path)
    local = tmp_path / "skills"
    canonical = local / IDENT.removeprefix("official/")
    canonical.parent.mkdir(parents=True)
    canonical.symlink_to(folder, target_is_directory=True)
    assert cli(tmp_path, "repair-official", NAME, "--restore", "--yes").returncode == 1
    assert canonical.is_symlink() and (folder / "SKILL.md").read_text() == CONTENT
    canonical.unlink()
    canonical.mkdir()
    (canonical / "SKILL.md").write_text("Original.")
    lock = local / ".hub/lock.json"
    lock.write_text(json.dumps({"installed": {NAME: {"source": "github", "identifier": "another/repo"}}}))
    before = lock.read_bytes()
    assert cli(tmp_path, "repair-official", NAME, "--restore", "--yes").returncode == 0
    assert lock.read_bytes() == before and (canonical / "SKILL.md").read_text() == "Original."


def test_search_rows_read_as_installed_whatever_spelling_the_lock_has(tmp_path: Path) -> None:
    """main f73b3147f3 / 82d7e2dba7: the hub search marks a skill installed when the lock holds it, though the index
    names it `owner/repo/path` or a bare ClawHub slug and an install records `github/owner/repo/path` or
    `@owner/slug`. A same-named skill of another registry is not the installed one."""
    source(tmp_path)
    cache = tmp_path / "skills/.hub/index-cache/hermes-index.json"
    cache.write_text(json.dumps({"skills": [
        {"name": "pdf", "source": "github", "identifier": "anthropics/skills/skills/pdf", "repo": "anthropics/skills"},
        {"name": "PDF Signer", "source": "clawhub", "identifier": "pdf-signer"},
        {"name": "pdf-signer", "source": "lobehub", "identifier": "lobehub/pdf-signer"},
        {"name": "pdf-merge", "source": "skills.sh", "identifier": "skills-sh/acme/docs/pdf-merge"},
    ]}))
    (tmp_path / "skills/.hub/lock.json").write_text(json.dumps({"version": 1, "installed": {
        "pdf": {"identifier": "github/anthropics/skills/skills/pdf", "source": "github"},
        "pdf-signer": {"identifier": "@zed/pdf-signer", "source": "clawhub"},
    }}))
    client = Client(tmp_path)
    try:
        rows = client.ok("skills.search", {"query": "pdf", "limit": 20})["skills"]
        assert {row["identifier"]: row["installed"] for row in rows} == {
            "anthropics/skills/skills/pdf": True, "pdf-signer": True, "lobehub/pdf-signer": False,
            "skills-sh/acme/docs/pdf-merge": False}
    finally:
        client.close()
