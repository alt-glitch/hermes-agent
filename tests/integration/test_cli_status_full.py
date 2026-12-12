"""Full status stays local and read-only. Deep checks use a scripted model transport."""

import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import httpx
import psutil
import pytest

from hermes.cli.commands.status.report import Report, _checks
from hermes.store.sessions import open_state


def full(home: Path, *extra: str) -> str:
    done = subprocess.run([str(Path(sys.executable).with_name("hermes")), "status", *extra],
                          env={"HERMES_HOME": str(home), "HOME": str(home.parent), "TERM": "dumb", "TZ": "UTC",
                               "PATH": "/usr/bin:/bin", "HTTPS_PROXY": "http://127.0.0.1:9"},
                          cwd=home.parent, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=20,
                          check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_full_status_uses_the_active_profile_and_never_renews_or_prints_secrets(tmp_path: Path) -> None:
    home = tmp_path / "profiles" / "lab"
    home.mkdir(parents=True)
    (tmp_path / ".env").write_text("TAVILY_API_KEY=unrelated-profile-value\n")
    (home / ".env").write_text("TELEGRAM_BOT_TOKEN=123:test\nTELEGRAM_HOME_CHANNEL=404\n"
                              "KEENABLE_API_KEY=sensitive-keenable-value\nVERCEL_OIDC_TOKEN=synthetic-vercel\n"
                              "TERMINAL_ENV=vercel_sandbox\nTERMINAL_VERCEL_RUNTIME=python3.13\n")
    auth = home / "auth.json"
    auth.write_text(json.dumps({
        "providers": {
            "openai-codex": {"tokens": {"access_token": "old-token", "refresh_token": "unused-token"}},
            "nous": {"access_token": "old-token", "agent_key": "synthetic-token",
                     "portal_base_url": "https://user:synthetic-pass@portal.example/?key=synthetic-param",
                     "inference_base_url": "https://inference.example/v1#synthetic-fragment"},
        },
        "credential_pool": {
            "anthropic": [{"id": "a", "access_token": "synthetic-pool-secret", "last_status": "exhausted"}],
            "openrouter": [{"id": "b", "source": "env:OPENROUTER_API_KEY", "access_token": ""}],
        },
    }))
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    text = full(home, "--full")
    assert full(home, "--all") == text
    assert "Deep Checks" not in text
    assert "Anthropic     ✓ (auth pool)" in text and "OpenRouter    ✗ (not set)" in text
    assert "Tavily        ✗ (not set)" in text and "Keenable      ✓ sens...alue" in text
    assert "Telegram      ✓ configured (home: 404)" in text and str(auth) in text
    assert "python3.13" in text and "OIDC token via VERCEL_OIDC_TOKEN" in text
    assert "https://portal.example" in text and "https://inference.example/v1" in text
    assert not any(key in text for key in ("123:test", "synthetic-", "old-token", "unused-token",
                                           "sensitive-keenable-value", "unrelated-profile-value"))
    assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


def test_full_counts_the_latest_gateway_mapping_and_preserves_the_active_writer(tmp_path: Path) -> None:
    home = tmp_path / "home"
    open_state(home).close()
    (home / "sessions").mkdir()
    (home / "sessions" / "sessions.json").write_text('{"_meta":{},"first":{},"second":{}}')
    contents = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert "Active:       2 session(s)" in full(home, "--full")
    assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == contents
    path = home / "state.db"
    wal = home / "state.db-wal"
    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.executemany("INSERT INTO sessions(id, source, session_key, started_at, ended_at) "
                           "VALUES (?, 'telegram', ?, ?, ?)",
                           [("a", "room", 1, None), ("b", "room", 2, 3), ("c", "work", 5, None)])
        writer.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES"
                       " ('c', 'user', 'private words', ?)", (time.time(),))
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE sessions SET ended_at = 6 WHERE id = 'c'")
        before = path.read_bytes(), wal.read_bytes()
        text = full(home, "--full")
        assert "Active:       1 session(s)" in text and "just now" in text
        assert "private words" not in text
        assert (path.read_bytes(), wal.read_bytes()) == before
        copied = tmp_path / "restored"
        copied.mkdir()
        (copied / path.name).write_bytes(before[0])
        (copied / wal.name).write_bytes(before[1])
        assert "Active:       1 session(s)" in full(copied, "--full")
        assert not (copied / "state.db-shm").exists()
        assert ((copied / path.name).read_bytes(), (copied / wal.name).read_bytes()) == before


def test_legacy_slot_count_ignores_recycled_pids_and_does_not_prune(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "runtime").mkdir(parents=True)
    (home / "config.yaml").write_text("max_concurrent_sessions: 4\n")
    registry = home / "runtime" / "active_sessions.json"
    proc = psutil.Process()
    slot = {"surface": "desktop", "session_id": "active-chat", "pid": proc.pid,
            "process_start_time": proc.create_time(), "started_at": time.time() - 7800}
    registry.write_text(json.dumps({"entries": [slot, dict(slot, process_start_time=42, session_id="stale-chat")]}))
    before = registry.read_bytes()
    text = full(home, "--full")
    assert "1/4 in use" in text and "active-chat" in text and "2h10m" in text
    assert "stale-chat" not in text
    assert registry.read_bytes() == before and list(registry.parent.iterdir()) == [registry]


@pytest.mark.parametrize(("status", "label"), [(200, "✓ reachable"), (401, "✗ error (401)")])
def test_deep_check_reports_only_the_response_status(monkeypatch: pytest.MonkeyPatch, status: int, label: str) -> None:
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.headers["Authorization"]))
        return httpx.Response(status, text="not part of public status")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(httpx, "get", client.get)
        out = Report(lambda text, *_: text)
        _checks(out, "synthetic")
        assert seen == [("GET", "https://openrouter.ai/api/v1/models", "Bearer synthetic")]
        assert f"  OpenRouter:   {label}" in out.lines
        assert "synthetic" not in str(out.lines) and "not part" not in str(out.lines)


def test_passive_read_survives_the_first_writer_and_checkpoint(tmp_path: Path) -> None:
    from hermes.store.db import inspect_database

    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as setup:
        setup.executescript("PRAGMA journal_mode=wal; CREATE TABLE a AS SELECT 'before' x;"
                            "CREATE TABLE b AS SELECT 'before' x;")
    with inspect_database(path) as observer:
        observer.execute("BEGIN")
        assert observer.execute("SELECT x FROM a").fetchone() == ("before",)
        with closing(sqlite3.connect(path, timeout=0.2)) as writer:
            writer.executescript("BEGIN; UPDATE a SET x='after'; UPDATE b SET x='after'; COMMIT;")
            assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        assert observer.execute("SELECT a.x, b.x FROM a,b").fetchone() == ("before", "before")
    with inspect_database(path) as observer:
        assert observer.execute("SELECT a.x, b.x FROM a,b").fetchone() == ("after", "after")
    assert list(tmp_path.iterdir()) == [path]


def test_passive_read_retries_changes_during_copy_and_releases_each_snapshot(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.store.db import inspect_database

    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as setup:
        setup.executescript("PRAGMA journal_mode=wal; CREATE TABLE t AS SELECT 'old' x;")
    copied: list[Path] = []
    copy = Path.copy

    def race(source: Path, target: Path) -> Path:
        snapshot = copy(source, target)
        copied.append(snapshot)
        if len(copied) == 1:
            with closing(sqlite3.connect(path, isolation_level=None)) as writer:
                writer.execute("UPDATE t SET x='new'")
        return snapshot

    monkeypatch.setattr(Path, "copy", race)
    with inspect_database(path) as observer:
        assert observer.execute("SELECT x FROM t").fetchone() == ("new",)
        assert len(copied) == 2 and not copied[0].exists() and copied[1].is_file()
    assert not copied[1].exists()
    assert list(tmp_path.iterdir()) == [path]


def test_status_distinguishes_a_shared_gateway_from_an_old_lock_record(tmp_path: Path) -> None:
    from hermes.core import proc

    root = tmp_path / "h"
    child = root / "profiles" / "lab"
    child.mkdir(parents=True)
    (root / "gateway_state.json").write_text('{"served_profiles":["default","lab"]}')
    lease = proc.acquire(root / "gateway.lock")
    assert isinstance(lease, proc.Lease)
    with lease:
        host = full(root, "--full")
        assert "Serves:       lab" in host
        assert f"PID(s):       {lease.record.owner.pid}" in host
        assert "✓ running (via the default-profile multiplexer)" in full(child)
        before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
        detail = full(child, "--full")
        assert "✓ running (via the default-profile multiplexer)" in detail
        assert "Manage with:  hermes gateway status" in detail
        assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    # The holder of the old record is still alive, but has dropped the lease.
    assert "✗ stopped" in full(root)
    assert "✗ stopped" in full(child, "--full")


@pytest.mark.skipif(sys.platform != "linux", reason="systemd on Linux")
def test_full_distinguishes_the_host_manager_from_a_registered_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.core import platform
    from hermes.core.home import Home
    from hermes.gateway.service import systemd

    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(home), "PATH": str(tmp_path),
           "XDG_CONFIG_HOME": str(tmp_path / "xdg"), "TERM": "dumb"}
    trap = home / "systemctl"
    trap.write_text("#!/bin/sh\ntouch wrong-tool-called\n")
    trap.chmod(0o755)
    (home / ".env").write_text(f"PATH={home}:/usr/bin\n")
    tool = tmp_path / "systemctl"
    # systemctl distinguishes an inactive unit (3) from a failed query (1).
    tool.write_text('#!/bin/sh\n[ "$*" = is-system-running ] && { echo degraded; exit 0; }\n'
                    'case "$*" in "--user is-active --quiet "*) exit 3 ;; *) exit 1 ;; esac\n')
    tool.chmod(0o755)

    def run() -> str:
        return subprocess.check_output([str(Path(sys.executable).with_name("hermes")), "status", "--full"],
                                       cwd=tmp_path, env=env, text=True, timeout=20)

    if platform.is_container():
        pytest.skip("container supervisor")
    first = run()
    assert "Manager:      systemd (user)" in first and "installed but stopped" not in first
    unit = systemd.unit_path(Home.at(home), env)
    unit.parent.mkdir(parents=True)
    unit.touch()
    assert "Service:      installed but stopped" in run()
    tool.write_text('#!/bin/sh\n[ "$*" = is-system-running ] && echo degraded\n')
    unavailable = run()
    assert "Service:      unknown" in unavailable and "installed but stopped" not in unavailable
    assert not (tmp_path / "wrong-tool-called").exists()
    monkeypatch.setitem(env, "PATH", "")
    assert "Manager:      manual process" in run()


@pytest.mark.parametrize("kind", ["named", "alias", "invalid-folder"])
def test_marked_home_inventory_never_opens_dotenv_and_still_sees_host_keys(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    from types import SimpleNamespace

    from hermes.cli.argv import scan
    from hermes.cli.commands import status
    from hermes.cli.commands.config import effective, read
    from hermes.cli.context import Context
    from hermes.core.home import Home

    path = tmp_path / "profiles" / "work"
    path.mkdir(parents=True)
    folder = tmp_path / "profiles_run_elsewhere"
    if kind == "invalid-folder":
        folder.write_text("unavailable")
    else:
        folder.mkdir()
        (folder / "work.json").write_text("malformed")
    (path / ".env").write_text("OPENROUTER_API_KEY=private\n")
    if kind == "alias":
        alias = path.with_name("alternate")
        alias.symlink_to(path, target_is_directory=True)
        path = alias
    home = Home.at(path)
    env = {"HOME": str(tmp_path), "OPENROUTER_API_KEY": "host"}
    previous = Path.open

    def check_open(self: Path, *args, **kwargs):
        if self.name == ".env":
            pytest.fail("opened a remote profile's .env")
        return previous(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", check_open)
    monkeypatch.setattr(status, "_plugin_table", lambda *_: pytest.fail("loaded the remote profile's plugins"))
    ctx = Context(scan(["config", "show"]), home, env, SimpleNamespace())
    assert effective.secrets(ctx)["OPENROUTER_API_KEY"] == "host"
    assert read.load(ctx).env_value("OPENROUTER_API_KEY") == "host"
    assert status.turn_view(home, env).environ["OPENROUTER_API_KEY"] == "host"
