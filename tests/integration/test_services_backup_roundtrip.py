"""`hermes backup` then `hermes import`, through the real `hermes` process, on generated homes holding
what real homes hold: a live WAL database with rows only in its `-wal`, a kanban board, profiles,
media and caches, a symlink out of the home, AppleDouble `._x.db` files, a zero-byte `.db`, files
dated before 1980, runtime pids and locks, a retired WAL capture.

The restored home must equal the source file for file (databases by their rows), less exactly what
the exclusion rule names; the import must never change the home when the archive is damaged.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

HERMES = Path(sys.executable).parent / "hermes"


def run(home: Path, user: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    env = {"HERMES_HOME": str(home), "HOME": str(user), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TERM": "dumb"}
    return subprocess.run([str(HERMES), *args], env=env, input=stdin, capture_output=True, text=True,
                          timeout=120, check=False)


def write(path: Path, data: str | bytes, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    if mode is not None:
        path.chmod(mode)


def database(path: Path, table: str, rows: int, *, wal: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, body TEXT)")
    conn.executemany(f"INSERT INTO {table}(body) VALUES (?)", [(f"row {i}",) for i in range(rows)])
    conn.commit()
    return conn


def state_db(path: Path, sessions: int, messages: int) -> sqlite3.Connection:
    conn = database(path, "sessions", sessions, wal=True)
    conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, body TEXT)")
    conn.executemany("INSERT INTO messages(body) VALUES (?)", [(f"m{i}",) for i in range(messages)])
    conn.commit()
    return conn


@pytest.fixture
def source(tmp_path: Path) -> Iterator[Path]:
    """A home whose `state.db` stays open in WAL mode, so its newest rows live only in the `-wal`."""
    home = tmp_path / "src"
    write(home / "config.yaml", "model:\n  default: m\n", 0o644)
    write(home / ".env", "OPENROUTER_API_KEY=k\n", 0o644)
    write(home / "auth.json", '{"providers": {}}\n', 0o644)
    write(home / "SOUL.md", "soul\n")
    write(home / "memories" / "MEMORY.md", "remember\n")
    write(home / "skills" / "a" / "SKILL.md", "---\nname: a\n---\n")
    write(home / "skills" / "a" / "scripts" / "run.sh", "#!/bin/sh\n", 0o755)
    write(home / "skills" / "a" / "models" / "kept.txt", "a skill's own models/ is user data\n")
    write(home / "skills" / ".archive" / "old" / "SKILL.md", "archived\n")
    write(home / "cron" / "jobs.json", '{"jobs": [{"id": "j1", "name": "daily", "enabled": true, '
          '"schedule": {"kind": "cron", "expr": "0 9 * * *"}}]}')
    write(home / "cache" / "images" / "photo.png", b"\x89PNG media")
    write(home / "cache" / "models_dev.json", "{}")
    write(home / "profiles" / "work" / "config.yaml", "model: w\n")
    write(home / "profiles" / "work" / "memories" / "USER.md", "user\n")
    write(home / "profiles" / "work" / "node_modules" / "x" / "index.js", "x")
    write(home / "profiles" / "work" / "installs" / "venv.txt", "machine")
    write(home / "node_modules" / "dep" / "a.js", "dep")
    write(home / "hermes-agent" / "README.md", "code")
    write(home / "backups" / "old.zip", b"PK")
    write(home / "gateway.pid", "123")
    write(home / "gateway_state.json", '{"state": "running"}')
    write(home / "logs" / "agent.log", "log\n")
    write(home / "._state.db", b"\x00\x05\x16\x07" + b"\x00" * 60)  # AppleDouble: named .db, not a database
    write(home / "cron.db", b"")  # zero bytes
    write(home / "skills" / "a" / "old.md", "dated 1975\n")
    os.utime(home / "skills" / "a" / "old.md", (157766400, 157766400))
    write(home / "profiles" / "work" / "state.db.retired-wal-1-2" / "manifest.json", "{}")
    (home / "outside-link").symlink_to(tmp_path)
    database(home / "kanban.db", "tasks", 3).execute("CREATE TABLE task_events(id)").connection.close()
    writer = state_db(home / "state.db", 4, 10)
    writer.execute("INSERT INTO messages(body) VALUES ('only in the wal')")
    writer.commit()
    assert (home / "state.db-wal").stat().st_size > 0
    yield home
    writer.close()


LEFT_OUT = {"node_modules/dep/a.js", "hermes-agent/README.md", "backups/old.zip", "gateway.pid",
            "cache/models_dev.json", "profiles/work/node_modules/x/index.js", "profiles/work/installs/venv.txt",
            "profiles/work/state.db.retired-wal-1-2/manifest.json", "state.db-wal", "state.db-shm",
            ".backup.lock"}
NOT_RESTORED = {"gateway_state.json"}


def files(root: Path) -> dict[str, Path]:
    out = {}
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            path = Path(dirpath) / name
            if stat.S_ISREG(path.lstat().st_mode):
                out[path.relative_to(root).as_posix()] = path
    return out


def rows(path: Path) -> list[str]:
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def same(a: Path, b: Path) -> bool:
    if a.suffix == ".db" and a.read_bytes()[:16] == b"SQLite format 3\x00":
        return rows(a) == rows(b)
    return a.read_bytes() == b.read_bytes()


def test_a_restored_home_equals_its_source_less_the_exclusion_rule(source: Path, tmp_path: Path) -> None:
    user = tmp_path / "user"
    made = run(source, user, "backup", "-o", str(tmp_path / "out"))
    assert made.returncode == 0, made.stdout
    assert "Backup complete: " in made.stdout and f"{tmp_path / 'out.zip'}" in made.stdout
    assert stat.S_IMODE((tmp_path / "out.zip").stat().st_mode) == 0o600
    target = tmp_path / "restored"
    restored = run(target, user, "import", str(tmp_path / "out.zip"))
    assert restored.returncode == 0, restored.stdout
    have, had = files(target), files(source)
    assert set(have) == set(had) - LEFT_OUT - NOT_RESTORED
    assert [rel for rel in have if not same(had[rel], have[rel])] == []
    assert "only in the wal" in "".join(rows(target / "state.db"))
    assert (target / "cron.db").read_bytes() == b"" and (target / "._state.db").read_bytes()[:4] == b"\x00\x05\x16\x07"
    for secret in (".env", "auth.json", "state.db"):
        assert stat.S_IMODE((target / secret).stat().st_mode) == 0o600
    assert stat.S_IMODE((target / "config.yaml").stat().st_mode) & 0o007 == 0
    assert (target / "skills" / "a" / "scripts" / "run.sh").stat().st_mode & 0o100
    assert "Preserved 1 runtime state file(s)" in restored.stdout


def test_a_second_backup_waits_for_none_and_says_so(source: Path, tmp_path: Path) -> None:
    import fcntl

    with open(source / ".backup.lock", "a+b") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        busy = run(source, tmp_path, "backup", "-o", str(tmp_path / "b.zip"))
    assert (busy.returncode, busy.stdout) == (2, "Error: another Hermes backup is already running\n")
    assert not (tmp_path / "b.zip").exists()


def test_keep_prunes_only_older_complete_hermes_backups(source: Path, tmp_path: Path) -> None:
    out = tmp_path / "dir"
    for name in ("hermes-backup-2020-01-01-000000.zip", "hermes-backup-2020-01-02-000000.zip",
                 "hermes-backup-2020-01-03-000000.incomplete.zip", "mine.zip"):
        write(out / name, b"PK")
    made = run(source, tmp_path, "backup", "-o", str(out), "-k", "2")
    assert made.returncode == 0
    left = sorted(p.name for p in out.iterdir())
    assert left[:1] == ["hermes-backup-2020-01-02-000000.zip"] and "mine.zip" in left
    assert "hermes-backup-2020-01-03-000000.incomplete.zip" in left and len(left) == 4
    assert "Pruned 1 older hermes-backup-*.zip (keeping 2)." in made.stdout


def test_routines_paused_pauses_the_archive_copy_only(source: Path, tmp_path: Path) -> None:
    live_before = (source / "cron" / "jobs.json").read_bytes()
    made = run(source, tmp_path, "backup", "-o", str(tmp_path / "r.zip"), "--routines-paused")
    assert made.returncode == 0 and made.stdout.endswith("\nRoutines paused: 1\n")
    assert (source / "cron" / "jobs.json").read_bytes() == live_before
    import json

    job = json.loads(zipfile.ZipFile(tmp_path / "r.zip").read("cron/jobs.json"))["jobs"][0]
    assert (job["enabled"], job["state"], job["skip_missed_on_resume"]) == (False, "paused", True)


def test_an_import_over_newer_data_writes_into_the_live_database_and_says_what_went(source: Path,
                                                                                      tmp_path: Path) -> None:
    run(source, tmp_path, "backup", "-o", str(tmp_path / "old.zip"))
    target = tmp_path / "live"
    target.mkdir()
    keep = state_db(target / "state.db", 9, 40)
    inode = (target / "state.db").stat().st_ino
    out = run(target, tmp_path, "import", str(tmp_path / "old.zip"), "--force")
    assert out.returncode == 0, out.stdout
    assert (target / "state.db").stat().st_ino == inode
    assert keep.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 11  # the open reader sees the restore
    keep.close()
    assert "Session data replaced by older backup contents:" in out.stdout
    assert "state.db: 9 session(s) / 40 message(s) -> 4 / 11" in out.stdout


def test_a_damaged_archive_changes_nothing(source: Path, tmp_path: Path) -> None:
    run(source, tmp_path, "backup", "-o", str(tmp_path / "good.zip"))
    raw = bytearray((tmp_path / "good.zip").read_bytes())
    with zipfile.ZipFile(tmp_path / "good.zip") as zf:
        info = zf.getinfo("memories/MEMORY.md")
    raw[info.header_offset + 30 + len(info.filename) + 1] ^= 0xFF  # inside the member's data
    (tmp_path / "bad.zip").write_bytes(bytes(raw))
    target = tmp_path / "home"
    write(target / "config.yaml", "mine\n")
    before = {rel: p.read_bytes() for rel, p in files(target).items()}
    out = run(target, tmp_path, "import", str(tmp_path / "bad.zip"), "--force")
    assert out.returncode == 1
    assert "Error: backup archive is damaged (1 member(s) fail to decompress or fail their CRC); nothing was " \
           "restored:" in out.stdout
    assert {rel: p.read_bytes() for rel, p in files(target).items()} == before


def test_members_that_would_leave_the_home_are_refused(tmp_path: Path) -> None:
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("config.yaml", "ok\n")
        zf.writestr("../escape.txt", "no")
        zf.writestr("/abs.txt", "no")
        zf.writestr("C:/drive.txt", "no")
        zf.writestr("a\\..\\..\\back.txt", "no")
    target = tmp_path / "home"
    out = run(target, tmp_path / "user", "import", str(archive))
    assert out.returncode == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["evil.zip", "home"]
    assert files(target).keys() == {"config.yaml"}
    assert out.stdout.count("path traversal blocked") == 4


def test_a_hand_zipped_hermes_folder_imports_without_its_prefix(tmp_path: Path) -> None:
    archive = tmp_path / "hand.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(".hermes/config.yaml", "x: 1\n")
        zf.writestr(".hermes/skills/s/SKILL.md", "s\n")
    out = run(tmp_path / "home", tmp_path, "import", str(archive))
    assert out.returncode == 0
    assert "Detected archive prefix: '.hermes/' (will be stripped)" in out.stdout
    assert files(tmp_path / "home").keys() == {"config.yaml", "skills/s/SKILL.md"}


def test_quick_snapshot_has_mains_layout(source: Path, tmp_path: Path) -> None:
    import json

    out = run(source, tmp_path, "backup", "-q", "-l", "before")
    assert out.returncode == 0, out.stdout
    (snap,) = (source / "state-snapshots").iterdir()
    assert snap.name.endswith("-before") and out.stdout.startswith(f"State snapshot created: {snap.name}\n")
    meta = json.loads((snap / "manifest.json").read_text())
    assert list(meta) == ["id", "timestamp", "label", "file_count", "total_size", "files", "failed_dbs",
                          "oversized_skipped"]
    assert set(meta["files"]) == {"state.db", "config.yaml", ".env", "auth.json", "cron/jobs.json",
                                  "gateway_state.json", "kanban.db"}
    assert "only in the wal" in "".join(rows(snap / "state.db"))
    assert stat.S_IMODE(snap.stat().st_mode) == 0o700


def test_an_import_waits_for_no_running_gateway(source: Path, tmp_path: Path) -> None:
    from hermes.core import proc

    run(source, tmp_path, "backup", "-o", str(tmp_path / "b.zip"))
    target = tmp_path / "served"
    write(target / "config.yaml", "mine\n")
    lease = proc.acquire(target / "gateway.lock")  # what a running gateway holds
    assert isinstance(lease, proc.Lease)
    try:
        before = {rel: p.read_bytes() for rel, p in files(target).items()}
        out = run(target, tmp_path, "import", str(tmp_path / "b.zip"), "--force")
        assert out.returncode == 1
        assert f"Import refused; no files restored: Exclusive maintenance refused: Gateway runtime already owns " \
               f"profile {target}. Drain and stop the gateway, then retry." in out.stdout
        assert {rel: p.read_bytes() for rel, p in files(target).items()} == before
    finally:
        lease.release()
    assert run(target, tmp_path, "import", str(tmp_path / "b.zip"), "--force").returncode == 0


def test_an_import_waits_for_mains_gateway_too(source: Path, tmp_path: Path) -> None:
    import fcntl

    run(source, tmp_path, "backup", "-o", str(tmp_path / "b.zip"))
    target = tmp_path / "served"
    write(target / "profiles" / "work" / "config.yaml", "mine\n")
    with open(target / "profiles" / "work" / "gateway.lock", "a+") as lock:  # `main`'s gateway holds an flock
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        out = run(target, tmp_path, "import", str(tmp_path / "b.zip"), "--force")
    assert out.returncode == 1 and f"owns profile {target / 'profiles' / 'work'}." in out.stdout
    assert (target / "profiles" / "work" / "config.yaml").read_text() == "mine\n"
