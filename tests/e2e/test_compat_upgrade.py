"""A home written by another Hermes, met by this one at start: the real `hermes` process on synthetic homes
with the shapes found in long-lived homes (an older config version, a database from a newer version)."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HERMES = Path(sys.executable).with_name("hermes")


def hermes(home: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") and not k.endswith("_API_KEY")}
    env.update(HERMES_HOME=str(home), HOME=str(home.parent), TZ="UTC", NO_COLOR="1")
    return subprocess.run([str(HERMES), *argv], cwd=home.parent, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, check=False)


def test_an_older_config_is_upgraded_once_with_a_copy_and_one_line(tmp_path: Path) -> None:
    """Ten of fourteen real profiles were at config version 56 and this build read them as they were, so a
    leftover `delegation.max_iterations` kept capping subagents where `main` (which upgrades at start) would
    not. The first start upgrades the file, keeps the old one beside it, says so in one line; the second
    start changes nothing."""
    home = tmp_path / "home"
    home.mkdir()
    old = ("# my settings\n_config_version: 56\nmodel:\n  default: m1  # pinned\n"
           "delegation:\n  max_iterations: 250\n  max_spawn_depth: 2\n")
    (home / "config.yaml").write_text(old)
    (home / ".env").write_text("OPENAI_API_KEY=sk-invented\n")
    first = hermes(home, "config", "path")
    assert first.returncode == 0, first.stderr
    notices = [line for line in first.stderr.splitlines() if line.strip()]
    assert len(notices) == 1 and "from version 56 to version 57" in notices[0], first.stderr
    text = (home / "config.yaml").read_text()
    assert "_config_version: 57" in text and "max_iterations" not in text
    assert "# my settings" in text and "# pinned" in text  # the user's comments stay
    copies = sorted(p.name for p in home.iterdir() if ".bak-" in p.name)
    assert [c.split(".bak-")[0] for c in copies] == [".env", "config.yaml"]
    assert (home / next(c for c in copies if c.startswith("config"))).read_text() == old
    shown = hermes(home, "config", "show")
    assert shown.returncode == 0 and not shown.stderr.strip(), shown.stderr
    assert sorted(p.name for p in home.iterdir() if ".bak-" in p.name) == copies
    assert (home / "config.yaml").read_text() == text


def test_a_config_main_would_not_upgrade_is_left_alone(tmp_path: Path) -> None:
    """Unstamped, below the support floor, or stamped by a newer build: `main`'s start leaves these as
    they are, and so does this one (no copy, no line)."""
    for name, text in (("unstamped", "model: m1\n"), ("floor", "_config_version: 3\nmodel: m1\n"),
                       ("newer", "_config_version: 99\nmodel: m1\n")):
        home = tmp_path / name
        home.mkdir()
        (home / "config.yaml").write_text(text)
        done = hermes(home, "config", "path")
        assert done.returncode == 0 and "Upgraded" not in done.stderr, (name, done.stderr)
        assert (home / "config.yaml").read_text() == text
        assert not [p for p in home.iterdir() if ".bak-" in p.name]


def test_a_database_from_a_newer_hermes_is_one_line_not_a_traceback(tmp_path: Path) -> None:
    """A `state.db` this version cannot open (written by a newer Hermes) reached the user as a
    `SchemaMismatch` traceback on a one-shot, and as "not in this build" on `sessions list`. Each says
    which file and what to do in one line, exits 1 and leaves the file as it was."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("_config_version: 57\nmodel:\n  provider: custom\n  default: m\n"
                                      "  base_url: http://127.0.0.1:9/v1\n  api_key: k\n")
    from hermes.store.sessions import open_state

    open_state(home).close()  # a current file, as this build creates it
    conn = sqlite3.connect(home / "state.db")
    conn.execute("UPDATE schema_version SET version = 99")
    conn.commit()
    conn.close()
    before = (home / "state.db").read_bytes()
    for argv in (("sessions", "list"), ("sessions", "stats"), ("-z", "hi")):
        done = hermes(home, *argv)
        assert done.returncode == 1, (argv, done.stdout, done.stderr)
        assert "Traceback" not in done.stderr and "not in this build" not in done.stderr, done.stderr
        lines = [line for line in done.stderr.splitlines() if line.strip()]
        assert len(lines) == 1 and "newer Hermes" in lines[0], done.stderr
    assert (home / "state.db").read_bytes() == before


def test_a_retired_wal_capture_beside_state_db_is_neither_tripped_on_nor_touched(tmp_path: Path) -> None:
    """`main` (d616424571, #105670) keeps a lost WAL generation as `state.db.retired-wal-<utc>-<pid>/`
    (`manifest.json`, the WAL, the main image) beside the database: an operator's recovery artifact that
    must never be merged, moved apart or deleted (64fe13a647: backups leave the directory out whole). A real
    home carries two. Reading, writing, the doctor and a backup run beside it; it stays byte for byte."""
    from tests.property.test_store_upgrade import main_file

    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("_config_version: 57\n")
    main_file(home / "state.db")
    capture = home / "state.db.retired-wal-20261111-062952-1008402"
    capture.mkdir()
    (capture / "manifest.json").write_text('{"version": 1, "trigger": "halt"}\n')
    (capture / "state.db").write_bytes((home / "state.db").read_bytes())
    (capture / "state.db-wal").write_bytes(b"\x37\x7f\x06\x82" + bytes(28))

    def snapshot() -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in sorted(capture.iterdir())}

    before = snapshot()
    archive = tmp_path / "out.zip"
    for argv in (("sessions", "list"), ("sessions", "stats"), ("doctor",), ("backup", "-o", str(archive))):
        done = hermes(home, *argv)
        assert "Traceback" not in done.stderr + done.stdout, (argv, done.stderr)
        assert done.returncode in (0, 1), (argv, done.stderr)
    assert snapshot() == before
    import zipfile

    with zipfile.ZipFile(archive) as packed:
        assert not [n for n in packed.namelist() if ".retired-wal-" in n]
