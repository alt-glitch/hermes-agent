"""`hermes sessions recover` salvages a damaged `state.db` into a new database as `main` does.

The way on that `sessions repair` names when no strategy heals a file. `main` writes a history (three sessions of
four messages); cases: that file healthy, with an index that lost its entries, and with a damaged `messages` page
(nothing salvages its rows); each through `--inspect-only`, `--output`, `--output --allow-partial`, and the usage
errors. Both trees on their own copies: the same verdict lines and exit code (progress redraws aside), the same
inspection (`recoverable`, the required tables' readability and counts), the same verdict fields (`complete`,
`partial`, `verified`, the canonical tables' recovered counts); a complete recovery holds the source's sessions and
messages, and the source is never written. Skipped without `HERMES_MAIN`.
"""

import hashlib
import json
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.differential.baseline import requires_baseline, run_baseline

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
WRITE = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
db = SessionDB(Path(json.load(sys.stdin)) / "state.db")
for n in range(3):
    db.create_session(f"s{n}", "cli", model="m")
    for k in range(4):
        db.append_message(f"s{n}", "user" if k % 2 == 0 else "assistant", f"zanzibar {n} {k} " + "pad " * 50)
db.close()
print("{}")
"""
_PROGRESS = re.compile(r"^  \w+: [\d,/]*$")


def _page(db: Path, name: str, offset_bytes: slice, fill: bytes) -> None:
    with closing(sqlite3.connect(db)) as conn:
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    data = bytearray(db.read_bytes())
    start = (root - 1) * size
    data[start + offset_bytes.start:start + offset_bytes.stop] = fill
    db.write_bytes(bytes(data))


DAMAGE = {
    "healthy": lambda db: None,
    "index-lost-entries": lambda db: _page(db, "idx_messages_session", slice(3, 5), b"\x00\x00"),
    "damaged-messages-page": lambda db: _page(db, "messages", slice(0, 64), b"\xff" * 64),
}
FORMS = {
    "inspect": ["--inspect-only"],
    "recover": ["--output", "out.db"],
    "partial": ["--output", "out.db", "--allow-partial"],
}


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
    with closing(sqlite3.connect(base / "state.db", isolation_level=None)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode=DELETE")
    return base


def _run(side: str, home: Path, argv: list[str]) -> tuple[int, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=home, stdin=subprocess.DEVNULL,
                          timeout=600)
    if side == "main":
        stop_daemons(home)
    return done.returncode, done.stdout.replace("\r", "\n").replace(str(home), "<home>")


def _homes(tmp_path: Path, written: Path, kind: str) -> dict[str, Path]:
    homes = {}
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        shutil.copy2(written / "state.db", home / "source.db")
        DAMAGE[kind](home / "source.db")
        homes[side] = home
    return homes


def _lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip() and not _PROGRESS.match(line)]


def _inspection(report: dict[str, object]) -> dict[str, object]:
    tables = report["tables"] if "tables" in report else report["inspection"]["tables"]  # type: ignore[index]
    assert isinstance(tables, dict)
    return {name: (tables[name]["available"], tables[name]["rows"]) for name in ("sessions", "messages")}


@pytest.mark.parametrize("kind", list(DAMAGE))
@pytest.mark.parametrize("form", list(FORMS))
def test_recover_as_main(written: Path, tmp_path: Path, kind: str, form: str) -> None:
    homes = _homes(tmp_path, written, kind)
    digest = hashlib.sha256((homes["new"] / "source.db").read_bytes()).hexdigest()
    said = {side: _run(side, home, ["sessions", "recover", "--source", "source.db", *FORMS[form]])
            for side, home in homes.items()}
    assert hashlib.sha256((homes["new"] / "source.db").read_bytes()).hexdigest() == digest  # the source untouched
    if form == "inspect":
        reports = {side: json.loads(out) for side, (_code, out) in said.items()}
        assert said["new"][0] == said["main"][0]
        assert reports["new"]["recoverable"] == reports["main"]["recoverable"]
        assert _inspection(reports["new"]) == _inspection(reports["main"])
        return
    assert (said["new"][0], _lines(said["new"][1])) == (said["main"][0], _lines(said["main"][1])), said
    # The rebuilt copy holds every chat: owner-only as `main` makes it (its StoreHolder secures any store it opens).
    modes = {side: stat.S_IMODE((home / "out.db").stat().st_mode) for side, home in homes.items()
             if (home / "out.db").exists()}
    assert modes.get("new") == modes.get("main"), modes
    reports = {side: json.loads((home / "out.db.recovery.json").read_text()) for side, home in homes.items()}
    for key in ("complete", "partial", "verified", "installed"):
        assert reports["new"][key] == reports["main"][key], key
    for table in ("sessions", "messages", "system_prompts"):
        assert reports["new"]["verification"]["table_counts"].get(table) == \
            reports["main"]["verification"]["table_counts"].get(table), table
    if reports["new"]["complete"]:
        with closing(sqlite3.connect(f"file:{homes['new'] / 'out.db'}?mode=ro", uri=True)) as conn:
            ours = conn.execute("SELECT id, session_id, role, content FROM messages ORDER BY id").fetchall()
        with closing(sqlite3.connect(f"file:{written / 'state.db'}?mode=ro", uri=True)) as conn:
            assert ours == conn.execute("SELECT id, session_id, role, content FROM messages ORDER BY id").fetchall()


@pytest.mark.parametrize("argv", [["--inspect-only", "--output", "x.db"], ["--inspect-only", "--allow-partial"],
                                  [], ["--output", "x.db", "--report", "taken.json"]])
def test_usage_errors_as_main(written: Path, tmp_path: Path, argv: list[str]) -> None:
    homes = _homes(tmp_path, written, "healthy")
    for home in homes.values():
        (home / "taken.json").write_text("{}")
    said = {side: _run(side, home, ["sessions", "recover", "--source", "source.db", *argv])
            for side, home in homes.items()}
    assert said["new"] == said["main"]
