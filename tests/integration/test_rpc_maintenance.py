"""Command Center operations through the serving process and local stand-ins."""

import contextlib
import json
import os
import re
import subprocess
import sys
import urllib.request
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.services import diagnostics, maintenance, security


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text("curator:\n  prune_builtins: false\n")
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


def test_paused_backup_matches_the_desktop_transfer_picker(backend: Client, tmp_path: Path) -> None:
    # Only a deliberately paused copy may pass the Electron transfer validator.
    result = backend.ok("maintenance.run", {"action": "backup", "routines_paused": True})
    path = Path(result["path"])
    assert result["success"] and path.parent == tmp_path / "backups"
    assert re.fullmatch(r"hermes-transfer-\d{4}-\d{2}-\d{2}-\d{6}-[a-f0-9]{16}\.zip", path.name)
    assert not path.stat().st_mode & 0o077
    assert zipfile.is_zipfile(path)


def test_full_private_backup_and_reset_one_file(backend: Client, tmp_path: Path) -> None:
    backend.ok("memory.set", {"target": "memory", "content": "Agent notes"})
    backend.ok("memory.set", {"target": "user", "content": "Person"})
    backend.ok("secrets.set", {"name": "MY_API_KEY", "value": "fictional-private-key"})
    result = backend.ok("maintenance.run", {"action": "backup"})
    assert result["success"] and "fictional-private-key" not in json.dumps(result)
    path = Path(result["path"])
    assert path.parent == tmp_path / "backups"
    assert path.name.startswith("hermes-backup-")
    assert not path.stat().st_mode & 0o077
    with zipfile.ZipFile(path) as archive:
        assert b"fictional-private-key" in archive.read(".env")
        assert archive.read("memories/MEMORY.md") == b"Agent notes"
    assert backend.fails("memory.reset", {"target": "invalid"}) == "invalid_params"
    memory = backend.ok("memory.reset", {"target": "memory"})
    assert memory == {"memory": "", "user": "Person"}
    assert not (tmp_path / "memories/MEMORY.md").exists()
    backend.ok("memory.reset", {"target": "all"})
    assert not (tmp_path / "memories/USER.md").exists()
    assert backend.fails("maintenance.run", {"action": "debug_share"}) == "invalid_params"


def test_curator_protects_locked_pinned_scheduled_and_unmanaged_skills(backend: Client, tmp_path: Path) -> None:
    root = tmp_path / "skills"
    old = {"created_at": "2022-08-10T12:00:00+00:00", "created_by": "agent"}
    usage = {"eligible": old, "pinned": {**old, "pinned": True}, "locked": {**old, "locked": True},
             "scheduled": old, "manual": {**old, "created_by": "user"}}
    for name in usage:
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\nBody.")
    (root / ".usage.json").write_text(json.dumps(usage))
    (tmp_path / "cron").mkdir(exist_ok=True)
    (tmp_path / "cron/jobs.json").write_text('{"jobs":[{"id":"x","skill":"scheduled","enabled":false}]}')
    assert backend.ok("curator.status")["enabled"]
    assert backend.ok("curator.pause", {"paused": True})["paused"]
    maintenance.run_due(Home.at(tmp_path), {})
    assert (root / "eligible/SKILL.md").is_file()
    assert not backend.ok("curator.pause", {"paused": False})["paused"]
    result = backend.ok("curator.run")
    assert "1 archived" in result["summary"]
    assert (root / ".archive/eligible/SKILL.md").read_text().endswith("Body.")
    for name in ("pinned", "locked", "scheduled", "manual"):
        assert (root / name / "SKILL.md").is_file()
    assert json.loads((root / ".usage.json").read_text())["eligible"]["state"] == "archived"
    assert json.loads((root / ".curator_ledger.jsonl").read_text())["actor"] == "curator"
    assert backend.ok("curator.status")["last_run_at"] == result["last_run_at"]
    (root / ".curator_state").write_text("{")
    assert backend.fails("curator.pause", {"paused": True}) == "conflict"
    assert (root / ".curator_state").read_text() == "{"


class _PasteService:
    """paste.rs: a POST answers *url*, a DELETE 204; every request is recorded."""

    def __init__(self, url: str) -> None:
        self.url, self.seen = url, []

    @contextlib.contextmanager
    def open(self, request: urllib.request.Request, timeout: float):
        del timeout
        self.seen.append((request.get_method(), request.full_url, request.data or b""))
        answer = self.url.encode() if request.get_method() == "POST" else b""
        yield SimpleNamespace(status=201 if request.get_method() == "POST" else 204, read=lambda: answer)


def test_summary_is_allowlisted_and_only_deletes_due_pastes(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    (tmp_path / "config.yaml").write_text("model:\n  api_key: private-key\nprivate-section: yes\n")
    (home.mkdir("logs") / "agent.log").write_text("2026-01-01 10:01:00 ERROR hermes: private-log\n")
    url = "https://paste.rs/fictional"
    service = _PasteService(url)
    assert diagnostics.share(home, "v1", {}, client=service) == url
    [(method, target, body)] = service.seen
    assert (method, target) == ("POST", "https://paste.rs/")
    assert b"private-" not in body
    assert b"agent.log                    1 lines scanned; ERROR 1" in body
    queue = tmp_path / "pastes/pending.json"
    assert [row["url"] for row in json.loads(queue.read_text())] == [url]   # deleted six hours from now
    queue.write_text(json.dumps([{"url": url, "expire_at": 0}, {"url": "https://invalid/", "expire_at": 0},
                                 {"url": "https://paste.rs/later", "expire_at": 4102444800}]))
    diagnostics.Pending(home).sweep(service)
    assert [(m, t) for m, t, _ in service.seen[1:]] == [("DELETE", url)]   # never a URL that is not a paste.rs paste
    assert [row["url"] for row in json.loads(queue.read_text())] == ["https://paste.rs/later"]


def test_audit_limits_requests_to_exact_dependencies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugins" / "private-name"
    plugin.mkdir(parents=True)
    (plugin / "requirements.txt").write_text("pinned[all]==1.2\nloose>=3\n")
    (tmp_path / "config.yaml").write_text(
        "mcp_servers:\n  private-server:\n    command: npx\n    args: [-y, '@scope/demo@1.1']\n")
    rows = list(security.discover(tmp_path, skip_venv=True))
    assert len(rows) == 2

    def mock(request: httpx.Request) -> httpx.Response:
        assert b"private" not in request.content
        if request.method == "POST":
            assert len(json.loads(request.content)["queries"]) == 2
            return httpx.Response(200, json={"results": [{"vulns": [{"id": "TEST-ID"}]}, {}]})
        return httpx.Response(200, json={"database_specific": {"severity": "high"}, "summary": "test notice"})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(mock)))
    report = security.audit(rows, {})
    assert report.fails("high") and not report.fails("critical")
    assert "test notice" in report.render()
    assert json.loads(report.render(structured=True))["finding_count"] == 1
    done = subprocess.run([sys.executable, "-I", "-m", "hermes.cli", "security", "audit", "--skip-venv",
                           "--skip-plugins", "--skip-mcp", "--json"], cwd=tmp_path,
                           env={**os.environ, "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path)},
                           capture_output=True, check=True)
    assert not json.loads(done.stdout)["finding_count"]


def test_automatic_sweep_defers_first_run_and_preserves_data_on_write_failure(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.tools.knowledge.skills import usage

    home = Home.at(tmp_path)
    root = home.mkdir("skills")
    state = root / ".curator_state"
    store = root / ".usage.json"
    old = {"created_at": "2020-01-02T10:00:00+00:00", "created_by": "agent"}
    content = json.dumps({"eligible": old, "parent": old, "linked": old})
    store.write_text(content)
    for name in ("eligible", "parent", "linked"):
        (root / name).mkdir()
        (root / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\nBody.")
    nested = root / "parent" / "nested"
    nested.mkdir()
    (nested / "SKILL.md").write_text("---\nname: nested\ndescription: user-owned\n---\nManual.")
    (root / "linked" / "README").symlink_to(nested / "SKILL.md")
    maintenance.run_due(home, {})
    assert "deferred" in json.loads(state.read_text())["last_run_summary"]
    assert (root / "eligible/SKILL.md").is_file()
    state.write_text(json.dumps({"last_run_at": old["created_at"]}))
    database = tmp_path / "state.db"
    database.touch()
    maintenance.run_due(home, {})
    assert (root / "eligible/SKILL.md").is_file()
    database.unlink()

    def full(*args: object, **kwargs: object) -> None:
        raise OSError("no space")

    with monkeypatch.context() as patch:
        patch.setattr(usage, "atomic_write", full)
        with pytest.raises(OSError, match="no space"):
            maintenance.run_due(home, {})
    assert (root / "eligible/SKILL.md").is_file() and store.read_text() == content
    assert not (root / ".curator_ledger.jsonl").exists()
    maintenance.run_due(home, {})
    assert (root / ".archive/eligible/SKILL.md").is_file()
    assert (root / "linked/README").is_symlink() and (nested / "SKILL.md").is_file()
    maintenance.run_due(home, {})
    assert json.loads(state.read_text())["run_count"] == 1


def test_linked_backup_and_memory_directories_do_not_write_through(backend: Client, tmp_path: Path) -> None:
    outside = tmp_path / "another-profile"
    outside.mkdir()
    (outside / "MEMORY.md").write_text("retained")
    (tmp_path / "backups").symlink_to(outside, target_is_directory=True)
    (tmp_path / "memories").symlink_to(outside, target_is_directory=True)
    assert backend.fails("maintenance.run", {"action": "backup"}) == "conflict"
    assert backend.fails("memory.reset", {"target": "memory"}) == "conflict"
    assert list(outside.iterdir()) == [outside / "MEMORY.md"]
