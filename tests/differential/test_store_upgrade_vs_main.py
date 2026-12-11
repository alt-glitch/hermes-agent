"""A `state.db` any released `main` wrote opens in the rewrite as `main` itself would leave it.

The files: one per schema version `main` ever shipped (1 to 35, three shapes of 31 and two of 33),
each created and filled by the bump commit's own code (`scripts/store/main_state_fixtures.py`).
For every file, against `main`'s newest code on a copy of the same file:

- the rows the rewrite's upgrade leaves equal the rows `main`'s open leaves (every table `main`
  has, every column, in `main`'s column order; message uids are random on both sides, so only
  their presence is compared), at version 35;
- `main`'s `sessions export` of its own upgrade equals the rewrite's export of the rewrite's
  upgrade (uids aside), and `main`'s export of the rewrite's upgrade equals the rewrite's byte for
  byte: `main` still opens and reads the file the rewrite upgraded;
- a second open changes nothing; an upgrade cut after any number of steps (before a step's
  transaction or inside it), or a process killed at a random moment, then opened again, ends with
  the rows an uninterrupted upgrade leaves;
- random histories written into the old files (fork markers, subagent and handoff rows, inline
  prompts, usage totals, duplicate titles without the unique index, orphans) upgrade to the rows
  `main` leaves for the same input (SQ-UPG, data steps).

Needs `HERMES_MAIN` (the checkout the fixtures are built from and `main`'s interpreter beside it).
`HERMES_STATE_FIXTURES` names an already built fixture directory to skip the build.
"""
from __future__ import annotations

import contextlib
import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main, venv

from hermes.store import SchemaMismatch, _state_upgrade, open_state
from hermes.store.migrate import Plan, Step, upgrade

pytestmark = requires_main

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "store" / "main_state_fixtures.py"
OVERLAY = ("lineage_root_id", "lineage_activity_at")
# Columns `main` adds to a table it creates lazily, the first time it uses it, and the rewrite at open.
LAZY = {"delivery_obligations": ("adapter_profile",)}
# Rows of `state_meta` that differ by nature (fresh ids, counters triggers bump) or by U12 (the plan).
VOLATILE_META = ("store_instance_id", "db_file_generation", "sessions_list_revision", "store_created_at_utc",
                 "legacy_refusal_repair")
LABELS = ["v1", "v2", *(f"v{n}" for n in range(4, 31)), "v31", "v31rt", "v31rel", "v32", "v33", "v33p", "v34",
          "v35"]

MAIN_OPEN = r"""
import json, sys
from pathlib import Path
from persistence import ProfileScope
from persistence.sqlite import SQLiteBackend, _registry
for db in map(Path, json.load(sys.stdin)):
    scope = ProfileScope(profile_dir=db.parent, name=db.parent.name)
    backend = SQLiteBackend({scope.hermes_home_key: db})
    try:
        backend.open(scope).messages.read_conversation("chat-a")
    finally:
        backend.close()
        _registry.close_all()
print("{}")
"""


def main_env(home: Path | None = None) -> dict[str, str]:
    base = environment()
    env = {k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR") if k in base}
    env.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", TZ="UTC", COLUMNS="100", NO_COLOR="1")
    if home is not None:
        env.update(HERMES_HOME=str(home), HOME=str(home.parent))
    return env


def main_open(paths: list[Path], scratch: Path) -> None:
    """`main`'s newest code opens each file (its upgrade runs on open), all in one process."""
    scratch.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([str(venv() / "bin" / "python"), "-c", MAIN_OPEN], input=json.dumps(list(map(str, paths))),
                          env=main_env(scratch), cwd=CHECKOUT, capture_output=True, text=True, timeout=900, check=False)
    assert done.returncode == 0, done.stderr[-3000:]


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory: pytest.TempPathFactory) -> Path:
    given = os.environ.get("HERMES_STATE_FIXTURES")
    if given:
        return Path(given)
    out = tmp_path_factory.mktemp("state-fixtures")
    env = dict(os.environ, HERMES_MAIN=str(CHECKOUT), MAIN_PYTHON=str(venv() / "bin" / "python"))
    done = subprocess.run([sys.executable, str(SCRIPT), str(out)], env=env, capture_output=True, text=True,
                          timeout=1800, check=False)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return out


@pytest.fixture(scope="module")
def main_upgraded(fixtures: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Every fixture home, opened once by `main`."""
    out = tmp_path_factory.mktemp("main-upgraded")
    for label in LABELS:
        shutil.copytree(fixtures / label, out / label)
    main_open([out / label / "state.db" for label in LABELS], out / "_main_home")
    return out


def rows(path: Path, shape: dict[str, list[str]] | None = None) -> tuple[dict[str, list[str]], dict[str, list]]:
    """The rows of every table (but the full-text index) on *shape*'s columns, or the file's own."""
    conn = sqlite3.connect(path)
    try:
        if shape is None:
            names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE "
                                                "'sqlite_%' AND name NOT LIKE 'messages_fts%'")]
            shape = {t: [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")') if r[1] not in OVERLAY] for t in names}
        found = {}
        for table, columns in shape.items():
            listed = ", ".join(f'"{c}"' for c in columns)
            got = conn.execute(f'SELECT {listed} FROM "{table}"').fetchall()
            if "message_uid" in columns:
                at = columns.index("message_uid")
                got = [(*r[:at], r[at] is not None, *r[at + 1:]) for r in got]
            if table == "state_meta":
                got = [r for r in got if r[0] not in VOLATILE_META and not r[0].startswith("hermes.upgrade.")]
            found[table] = sorted(got, key=repr)
        live = {t: [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")') if r[1] not in OVERLAY
                    and (r[1] in shape[t] or r[1] not in LAZY.get(t, ()))] for t in shape}
    finally:
        conn.close()
    assert live == shape, "column sets or order differ from main's"
    return shape, found


def version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT version FROM schema_version").fetchone()[0]
    finally:
        conn.close()


def file_bytes(path: Path) -> bytes:
    return b"".join(p.read_bytes() for p in (path, Path(f"{path}-wal")) if p.exists())


def assert_rows_equal(main_db: Path, ours: Path) -> None:
    shape, theirs = rows(main_db)
    _, mine = rows(ours, shape)
    for table in shape:
        assert mine[table] == theirs[table], f"{table} differs from main's"
    assert version(ours) == version(main_db) == 35


@pytest.mark.parametrize("label", LABELS)
def test_every_version_opens_as_main_leaves_it(label: str, fixtures: Path, main_upgraded: Path, tmp_path: Path) -> None:
    home = tmp_path / label
    shutil.copytree(fixtures / label, home)
    first = open_state(home)
    assert first.upgraded is not None
    first.close()
    assert_rows_equal(main_upgraded / label / "state.db", home / "state.db")
    before = file_bytes(home / "state.db")
    again = open_state(home)
    assert again.upgraded is None
    again.close()
    assert file_bytes(home / "state.db") == before
    assert len(list((home / "backups" / "state").iterdir())) == 1


def export(home: Path, ours: bool) -> str:
    argv = ["sessions", "export", "-"]
    if ours:
        command, env, cwd = [str(Path(sys.executable).parent / "hermes"), *argv], dict(
            PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", TZ="UTC", COLUMNS="100", NO_COLOR="1",
            HERMES_HOME=str(home), HOME=str(home.parent)), REPO
    else:
        command, env, cwd = [str(hermes()), *argv], main_env(home), CHECKOUT
    done = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


def without_uids(text: str) -> list[dict]:
    sessions = [json.loads(line) for line in text.splitlines()]
    for session in sessions:
        for message in session.get("messages", []):
            message["message_uid"] = message.get("message_uid") is not None
    return sessions


@pytest.mark.parametrize("label", LABELS)
def test_main_and_the_rewrite_read_the_same(label: str, fixtures: Path, main_upgraded: Path, tmp_path: Path) -> None:
    ours, theirs = tmp_path / "ours" / label, tmp_path / "theirs" / label
    shutil.copytree(fixtures / label, ours)
    shutil.copytree(main_upgraded / label, theirs)
    open_state(ours).close()
    read_by_us = export(ours, ours=True)
    assert len(read_by_us.splitlines()) == json.loads((fixtures / label / "fixture.json").read_text())["sessions"]
    assert without_uids(read_by_us) == without_uids(export(theirs, ours=False))
    assert export(ours, ours=False) == read_by_us


class Stop(Exception):
    pass


def cut(plan: Plan, after: int, within: bool) -> Plan:
    """*plan* stopped once *after* step transactions ran: before the next, or inside it after its
    statements ran, before the commit."""
    count = {"n": 0}

    def wrap(step: Step) -> Step:
        def apply(conn: sqlite3.Connection) -> None:
            if count["n"] == after:
                if within:
                    step.apply(conn)
                raise Stop
            step.apply(conn)
            count["n"] += 1
        return Step(step.name, step.needed, apply, step.chunked)

    return Plan([wrap(s) for s in plan.steps], plan.version, plan.newest, plan.ledger)


@pytest.mark.parametrize("label", LABELS)
def test_an_upgrade_cut_anywhere_converges(label: str, fixtures: Path, tmp_path: Path) -> None:
    reference = tmp_path / "ref"
    shutil.copytree(fixtures / label, reference)
    db = open_state(reference)
    steps = len(db.upgraded.applied) if db.upgraded else 0
    db.close()
    for after in range(steps + 1):
        for within in (False, True):
            home = tmp_path / f"cut{after}{within}"
            shutil.copytree(fixtures / label, home)
            with pytest.raises(Stop) if after < steps else _nothing():
                upgrade(home / "state.db", cut(_state_upgrade.plan(home / "state.db"), after, within),
                        backup_dir=None)
            open_state(home).close()
            assert_rows_equal(reference / "state.db", home / "state.db")
            shutil.rmtree(home)


class _nothing:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.mark.parametrize("label", LABELS)
def test_a_killed_open_converges(label: str, fixtures: Path, tmp_path: Path) -> None:
    reference = tmp_path / "ref"
    shutil.copytree(fixtures / label, reference)
    open_state(reference).close()
    rng = random.Random(label)
    for attempt in range(4):
        home = tmp_path / f"kill{attempt}"
        shutil.copytree(fixtures / label, home)
        child = subprocess.Popen([sys.executable, "-c", "import sys; from pathlib import Path; "
                                  "from hermes.store import open_state; open_state(Path(sys.argv[1])).close()",
                                  str(home)], stderr=subprocess.DEVNULL)
        time.sleep(rng.uniform(0.0, 0.25))
        child.send_signal(signal.SIGKILL)
        child.wait()
        open_state(home).close()
        assert_rows_equal(reference / "state.db", home / "state.db")


# --- random histories in old files, upgraded by both ------------------------------------------------

MARKERS = ["_branched_from", "_delegate_from", "_reset_from", "_chat_adopted", "_subagent_id"]
SOURCES = ["cli", "telegram", "subagent", "cron", "tool", "tui"]
REASONS = [None, "compression", "compression", "branched", "session_reset", "idle", "user_exit"]


def scribble(path: Path, rng: random.Random) -> None:
    """Sessions and messages with SQL, on whichever columns the file's version has."""
    conn = sqlite3.connect(path, isolation_level=None)
    have = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
    if "title" in have and rng.random() < 0.5:
        conn.execute("DROP INDEX IF EXISTS idx_sessions_title_unique")
    ids = [f"r{i}" for i in range(rng.randint(2, 9))]
    for i, sid in enumerate(ids):
        parent = rng.choice([None, None, *ids[:i], "chat-a", "missing-row"])
        config = {m: rng.choice([parent or "x", "x", "w-1", "w-2", True])
                  for m in rng.sample(MARKERS, rng.randint(0, 2))}
        row = {"id": sid, "source": rng.choice(SOURCES), "started_at": 2000.0 + rng.choice([i, -i, 0.5]),
               "parent_session_id": parent, "end_reason": rng.choice(REASONS), "ended_at": rng.choice([None, 2100.0]),
               "model_config": rng.choice([json.dumps(config), json.dumps(config), None, "not json"]),
               "title": rng.choice([None, None, "Same", "Same", "Same #2", "Other"]),
               "title_source": rng.choice([None, "user", "llm", "derived"]),
               "created_source": rng.choice([None, "subagent", "cli"]),
               "handoff_state": rng.choice([None, "pending", "completed", "failed", "other"]),
               "session_key": rng.choice([None, "", "agent:main:telegram:dm:42"]),
               "system_prompt": rng.choice([None, "inline prompt", "You are Hermes. Stored inline before v25."]),
               "input_tokens": rng.choice([0, 5]), "message_count": rng.choice([0, 3, 30]),
               "model": rng.choice([None, "m"])}
        row = {k: v for k, v in row.items() if k in have}
        try:
            conn.execute(f"INSERT INTO sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                         tuple(row.values()))
        except sqlite3.IntegrityError:
            row.pop("title", None)
            conn.execute(f"INSERT INTO sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                         tuple(row.values()))
        for _ in range(rng.randint(0, 3)):
            with contextlib.suppress(sqlite3.OperationalError):  # some versions' triggers refuse broken JSON
                conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                             (sid, rng.choice(["user", "assistant", "tool"]), rng.choice(["hi", "été", ""]), 2000.0))
    conn.close()


def test_random_histories_upgrade_as_main_does(fixtures: Path, tmp_path: Path) -> None:
    cases = int(os.environ.get("UPGRADE_DIFF_CASES", "60"))
    rng = random.Random(20261211)
    pairs = []
    for case in range(cases):
        label = rng.choice(LABELS)
        theirs, ours = tmp_path / "theirs" / f"c{case}", tmp_path / "ours" / f"c{case}"
        shutil.copytree(fixtures / label, theirs)
        scribble(theirs / "state.db", random.Random(case))
        shutil.copytree(theirs, ours)
        pairs.append((label, theirs, ours))
    main_open([theirs / "state.db" for _, theirs, _ in pairs], tmp_path / "_main_home")
    for label, theirs, ours in pairs:
        open_state(ours).close()
        try:
            assert_rows_equal(theirs / "state.db", ours / "state.db")
        except AssertionError as error:
            raise AssertionError(f"{ours.name} (from {label}): {error}") from error


def test_a_file_from_a_newer_hermes_is_refused_untouched(fixtures: Path, tmp_path: Path) -> None:
    home = tmp_path / "newer"
    shutil.copytree(fixtures / "v35", home)
    conn = sqlite3.connect(home / "state.db")
    conn.execute("UPDATE schema_version SET version = 99")
    conn.commit()
    conn.close()
    before = file_bytes(home / "state.db")
    with pytest.raises(SchemaMismatch, match="newer Hermes"):
        open_state(home)
    assert file_bytes(home / "state.db") == before
    assert not (home / "backups").exists()
