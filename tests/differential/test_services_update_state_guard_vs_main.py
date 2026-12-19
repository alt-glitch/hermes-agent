"""The state.db guard around an update, against `main` (`_run_pre_update_backup`, a writer that damages a
profile's database, then `_verify_and_restore_state_dbs_post_update` with this update's snapshot): the same screen,
and each profile's database holding the same rows afterwards, for the invoking home and each sibling profile.
"""

import json
import re
import sqlite3
import subprocess
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.core.units import byte_count
from hermes.services.update import state_guard
from hermes.services.update.backups import Mode, PreUpdate, siblings

pytestmark = requires_main

# The writer that runs while the update moves the code: plain file edits, the same on both sides.
_DAMAGE = {
    "healthy": "",
    "header-zeroed": """
p = home / "state.db"; b = bytearray(p.read_bytes()); b[:16] = bytes(16); p.write_bytes(bytes(b))
""",
    "truncated": """
p = home / "state.db"; p.write_bytes(p.read_bytes()[:50])
""",
    "pages-overwritten": """
p = home / "state.db"; b = bytearray(p.read_bytes()); b[4096 * 2:4096 * 4] = b"\\xa5" * 8192; p.write_bytes(bytes(b))
""",
    "sibling-damaged": """
p = home / "profiles" / "alpha" / "state.db"; b = bytearray(p.read_bytes()); b[4096 * 2:4096 * 4] = b"\\xa5" * 8192
p.write_bytes(bytes(b))
""",
    "no-snapshot-of-it": """
import shutil
for s in (home / "state-snapshots").iterdir():
    (s / "state.db").unlink(missing_ok=True)
p = home / "state.db"; b = bytearray(p.read_bytes()); b[4096 * 2:4096 * 4] = b"\\xa5" * 8192; p.write_bytes(bytes(b))
""",
}

# A second process holding the database while the guard runs (the gateway runs through the update): its
# connection, a transaction of the given kind, one read; it lets go when its stdin closes.
_HOLDER = ("import sqlite3, sys\nc = sqlite3.connect(sys.argv[1], isolation_level=None)\nc.execute(sys.argv[2])\n"
           "c.execute('SELECT count(*) FROM sqlite_master').fetchone()\nprint('held', flush=True)\nsys.stdin.read()\n")


def _hold(transaction: str) -> str:
    return f"""
import subprocess, sys
holder = subprocess.Popen([sys.executable, "-c", {_HOLDER!r}, str(home / "state.db"), {transaction!r}],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
assert holder.stdout.readline().strip() == "held"
"""


# A locked database proves nothing (main #147938: deferred, never rolled back).
_DAMAGE["healthy-but-locked"] = _hold("BEGIN EXCLUSIVE")

# Damage already there when the update starts (`main`'s check right after the snapshot speaks first).
_BEFORE = {"damaged-before-the-update": _DAMAGE["pages-overwritten"]}

_MAIN = """
import argparse, pathlib
from hermes_cli import update_cmd_maint
home = pathlib.Path({home!r})
{before}
snapshot = update_cmd_maint._run_pre_update_backup(argparse.Namespace(no_backup=False, backup=False))
{damage}
update_cmd_maint._verify_and_restore_state_dbs_post_update(snapshot)
"""

_MASKS = ((re.compile(r"\d{8}-\d{6}-pre-update"), "<snapshot>"),
          (re.compile(r"replaced-\d{8}-\d{6}-\d+"), "replaced-<x>"))


def _database(path: Path, rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA page_size = 4096")
    conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT)")
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, content TEXT)")
    conn.executemany("INSERT INTO sessions VALUES (?, ?)", [(f"s{i}", f"session {i}") for i in range(rows)])
    conn.executemany("INSERT INTO messages (session_id, content) VALUES (?, ?)",
                     [(f"s{i % rows}", "x" * 300) for i in range(rows * 10)])
    conn.commit()
    conn.close()


def _home(user: Path) -> Path:
    home = user / ".hermes"
    _database(home / "state.db", 40)
    _database(home / "profiles" / "alpha" / "state.db", 25)
    (home / "config.yaml").write_text("model:\n  default: m\n")
    (home / "profiles" / "alpha" / "config.yaml").write_text("model:\n  default: a\n")
    return home


def _screen(text: str, user: Path) -> list[str]:
    text = text.replace(str(user), "<user>")
    for pattern, mask in _MASKS:
        text = pattern.sub(mask, text)
    return text.splitlines()


def _state(home: Path) -> dict[str, object]:
    found: dict[str, object] = {}
    for where in (home, home / "profiles" / "alpha"):
        try:
            conn = sqlite3.connect(f"{(where / 'state.db').as_uri()}?mode=ro", uri=True)
            try:
                found[where.name] = conn.execute("SELECT count(*) FROM sessions").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error as error:
            found[where.name] = f"unreadable: {type(error).__name__}"
        # the kept database itself (a transient rollback journal copied beside it is no evidence either way)
        found[f"{where.name}/kept"] = len([p for p in where.glob("state.db.replaced-*")
                                           if not p.name.endswith(("-wal", "-shm", "-journal"))])
    return found


@pytest.mark.parametrize("damage", [*_DAMAGE, *_BEFORE])
def test_what_the_guard_says_and_restores_is_mains(tmp_path: Path, damage: str) -> None:
    main_user, ours_user = tmp_path / "main", tmp_path / "ours"
    main_home, home = _home(main_user), _home(ours_user)

    env = environment() | {"BENCH_HOME": str(main_home), "BENCH_CWD": str(main_user), "HOME": str(main_user),
                           "HERMES_HOME": str(main_home), "LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC"}
    before, after = _BEFORE.get(damage, ""), _DAMAGE.get(damage, "")
    script = _MAIN.format(home=str(main_home), before=before, damage=after)
    done = subprocess.run([str(launcher()), "python", "-c", script], env=env, capture_output=True, text=True,
                          timeout=300, check=False)
    assert done.returncode == 0, done.stderr

    lines: list[str] = []

    # The same writer main's side ran, run here as there (a holder it starts stays this process's child).
    scope: dict[str, object] = {"home": home}
    exec(before, scope)
    backup = PreUpdate(home, home, Mode.QUICK, 5, {"HOME": str(ours_user)})
    backup.take(lines.append)
    exec(after, scope)
    saved = backup.saved
    assert saved is not None
    try:
        state_guard.guard([("default home", home, saved.snapshot),
                           *((f"profile {n}", p, saved.siblings.get(n)) for n, p in siblings(home, home))],
                          lines.append)
    finally:
        holder = scope.get("holder")
        if isinstance(holder, subprocess.Popen):
            assert holder.stdin is not None
            holder.stdin.close()
            holder.wait(timeout=60)

    assert _screen("".join(f"{line}\n" for line in lines), ours_user) == _screen(done.stdout, main_user)
    assert _state(home) == _state(main_home)
    if damage in _BEFORE:
        assert any(line.startswith("  ⚠ state.db integrity check FAILED after snapshot") for line in lines), lines
    if damage in ("pages-overwritten", "sibling-damaged"):
        assert any(line.startswith("  ✓ Auto-restored from snapshot") for line in lines), lines


_VERIFY_MAIN = """
import json, pathlib, sys
from hermes_cli.backup_integrity import verify_sqlite_integrity
out = {}
for name, limit in json.loads(sys.argv[1]):
    found = verify_sqlite_integrity(pathlib.Path(sys.argv[2]) / name / "state.db", max_bytes=limit)
    out[f"{name}@{limit}"] = [found["valid"], found["message"], found["size"]]
print(json.dumps(out))
"""


def test_the_integrity_verdicts_are_mains(tmp_path: Path) -> None:
    """`verify` against `main`'s `verify_sqlite_integrity`, verdict, message and size, on the files the guard meets:
    missing, too small, no header, pages overwritten, a sound one, a schema page overwritten, a short file whose -wal
    holds nothing, a sound one whose pages are in its -wal (#140053), each under and over the size limit (the schema
    probe instead of a full walk, #70553). Each is a profile's `state.db`, which `main` verifies as its store file."""
    def at(name: str) -> Path:  # each file is a profile's `state.db`: main verifies it as its store file
        (tmp_path / name).mkdir(exist_ok=True)
        return tmp_path / name / "state.db"

    _database(at("sound"), 30)
    _database(at("pages"), 30)
    damaged = bytearray(at("pages").read_bytes())
    damaged[4096 * 2:4096 * 4] = b"\xa5" * 8192
    at("pages").write_bytes(bytes(damaged))
    sound = at("sound").read_bytes()
    at("small").write_bytes(sound[:50])
    at("headless").write_bytes(bytes(16) + sound[16:])
    at("schema").write_bytes(sound[:100] + b"\x5a" * 4096 + sound[4196:])
    at("missing")
    # a short main file whose -wal holds no page; a sound one in WAL mode, its pages still in the -wal
    at("stale-wal").write_bytes(sound[:50])
    (tmp_path / "stale-wal" / "state.db-wal").write_bytes(b"\x00" * 64)
    conn = sqlite3.connect(at("in-wal"))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE t (x)")
    conn.executemany("INSERT INTO t VALUES (?)", [("y" * 200,)] * 200)
    conn.commit()
    conn.close()
    names = ("missing", "small", "headless", "pages", "sound", "schema", "stale-wal", "in-wal")
    cases = [[name, limit] for name in names for limit in (2 << 30, 1000)]
    env = environment() | {"BENCH_HOME": str(tmp_path / "home"), "BENCH_CWD": str(tmp_path), "HOME": str(tmp_path),
                           "LC_ALL": "C.UTF-8"}
    done = subprocess.run([str(launcher()), "python", "-c", _VERIFY_MAIN, json.dumps(cases), str(tmp_path)],
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    ours = {f"{name}@{limit}": list(state_guard.verify(tmp_path / name / "state.db", max_bytes=byte_count(limit)))
            for name, limit in cases}
    assert ours == theirs


def test_a_damaged_database_another_process_holds_is_not_written_over(tmp_path: Path) -> None:
    """Not against `main`: there the restore's page copy retries a busy step forever and the update hangs (Python's
    `backup`; seen here at 300 s). Here the copy gives up once the holder outlasts its wait: nothing is replaced
    under the holder (a swapped file would split the database), nothing is kept aside, the screen says so."""
    home = _home(tmp_path / "ours")
    lines: list[str] = []
    backup = PreUpdate(home, home, Mode.QUICK, 5, {"HOME": str(tmp_path / "ours")})
    backup.take(lines.append)
    scope: dict[str, object] = {"home": home}
    exec(_DAMAGE["pages-overwritten"] + _hold("BEGIN"), scope)
    damaged = (home / "state.db").read_bytes()
    saved = backup.saved
    assert saved is not None
    try:
        state_guard.guard([("default home", home, saved.snapshot)], lines.append)
    finally:
        holder = scope["holder"]
        assert isinstance(holder, subprocess.Popen) and holder.stdin is not None
        holder.stdin.close()
        holder.wait(timeout=60)
    assert any(line.startswith("⚠ state.db is corrupted after update (default home)") for line in lines), lines
    assert "  ✗ Auto-restore refused or failed; state.db was not restored." in lines
    assert lines[-1] == "  ✗ Auto-restore did not complete; see the restore diagnostic above."
    assert (home / "state.db").read_bytes() == damaged
    assert not list(home.glob("state.db.replaced-*"))
