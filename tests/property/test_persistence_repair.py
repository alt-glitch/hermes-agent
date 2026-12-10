"""C07/C18: automatic repair of one damaged state.db runs at most ``_MAX_PERSISTENT_REPAIR_ATTEMPTS`` times across
restarts, whatever happens to the ledger file that counts the attempts.

The ledger sits beside the database, so it is written exactly when the disk is full. A write cut short at byte k
must leave the old ledger or the new one, never a torn file, and a ledger that cannot be read must count as an
exhausted budget, not as "never tried": otherwise every failed write resets the count and repair (with its forensic
backups) runs on every restart.

A full disk is ``RLIMIT_FSIZE``: a write past the limit fails with EFBIG, the same path as ENOSPC. Each ledger write
or repair pass runs in a forked child of a worker process, so the limit binds only that pass and the parent reads the
result back with the real reader. A pass can lose only its ledger writes (the disk fills after the scratch copy is
freed, or between the attempt and its record), every write (the disk is full throughout), or the process itself
(killed inside a strategy).
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from persistence.sqlite._state import repair

pytestmark = pytest.mark.platforms("linux")

_LIMIT = repair._MAX_PERSISTENT_REPAIR_ATTEMPTS
_REPO = Path(__file__).resolve().parents[2]

# Reads [db, op, fault, fsize] lines and forks a child per line to run the op under the fault. The strategies are
# replaced by one that heals nothing and writes one byte to a pipe per run, so the count of attempts that really ran
# survives the child even when every file write fails or the child dies. The /proc holder scan is stubbed: nothing
# else holds these files and it costs most of a pass. Replies [exit code, attempts, traceback].
_WORKER = r"""
import json, os, resource, signal, sys, traceback
from pathlib import Path
from persistence.sqlite._state import repair

UNLIMITED = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
attempts_pipe = None
fault = None

def limit_writes(fsize):
    resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, UNLIMITED))

def cut_ledger_writes(fsize):
    for name in ("_record_repair_outcome", "_write_repair_ledger"):
        if (real := getattr(repair, name, None)) is None:
            continue
        def cut(*args, _real=real, **kwargs):
            limit_writes(fsize)
            try:
                return _real(*args, **kwargs)
            finally:
                limit_writes(UNLIMITED)
        setattr(repair, name, cut)

def heal_nothing(scratch, report):
    os.write(attempts_pipe, b"x")
    if fault == "killed":
        os._exit(0)
    return report

repair._run_repair_strategies = heal_nothing
repair._db_opens_cleanly = lambda _path: "forced-unhealthy"
repair._live_writer_holds_db = lambda _path: False
ops = {
    "record": lambda db: repair._record_repair_outcome(db, repaired=False),
    "repair": lambda db: repair.repair_state_db_schema(db, backup=False),
}
faults = {"none": lambda fsize: None, "ledger": cut_ledger_writes, "disk": limit_writes, "killed": lambda fsize: None}
for line in sys.stdin:
    db, op, fault, fsize = json.loads(line)
    read_end, attempts_pipe = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_end)
        code = 0
        try:
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            faults[fault](fsize)
            ops[op](Path(db))
        except BaseException:
            os.write(attempts_pipe, ("!" + traceback.format_exc()).encode())
            code = 1
        os._exit(code)
    os.close(attempts_pipe)
    chunks = []
    while chunk := os.read(read_end, 65536):
        chunks.append(chunk)
    os.close(read_end)
    _, status = os.waitpid(pid, 0)
    marks, _, error = b"".join(chunks).decode().partition("!")
    print(json.dumps([os.waitstatus_to_exitcode(status), len(marks), error]), flush=True)
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    proc = subprocess.Popen(
        [sys.executable, "-c", _WORKER], cwd=_REPO, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env={**os.environ, "HERMES_HOME": str(home)},
    )

    def run(db: Path, op: str, fault: str, fsize: int = 0) -> int:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps([str(db), op, fault, fsize]) + "\n")
        proc.stdin.flush()
        code, attempts, error = json.loads(proc.stdout.readline())
        assert code == 0, error
        return attempts

    yield run
    assert proc.stdin is not None
    proc.stdin.close()
    proc.wait(timeout=30)


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> bytes:
    """A real database the worker reports as damaged: its bytes, and so its fingerprint, stay put across passes."""
    db = tmp_path_factory.mktemp("template") / "state.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, name TEXT)")
        conn.executemany("INSERT INTO sessions (name) VALUES (?)", [(f"s{i}",) for i in range(50)])
        conn.commit()
    return db.read_bytes()


def _damaged_db(directory: str, template: bytes) -> Path:
    db = Path(directory) / "state.db"
    db.write_bytes(template)
    return db


def _count(ledger: dict | None) -> tuple[str, int] | None:
    return None if ledger is None else (ledger.get("fingerprint", ""), ledger.get("failed_attempts", 0))


_PRIOR = st.one_of(st.none(), st.tuples(st.booleans(), st.integers(0, _LIMIT)))
_FSIZE = st.integers(0, 160)  # a ledger is about 100 bytes, so this spans "nothing written" to "all of it"


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(prior=_PRIOR, fsize=_FSIZE)
@example(prior=(True, 2), fsize=10)  # the baseline left '{"fingerpr' on disk, read back as "never tried"
@example(prior=(True, 2), fsize=0)
@example(prior=None, fsize=0)
def test_a_cut_short_ledger_write_leaves_the_old_count_or_the_new_one(worker, template, prior, fsize):
    with tempfile.TemporaryDirectory() as tmp:
        db = _damaged_db(tmp, template)
        fingerprint = repair._db_fingerprint(db)
        assert fingerprint is not None
        ledger_path = repair._repair_ledger_path(db)
        if prior is None:
            old = None
            new = (fingerprint, 1)
        else:
            same_file, failed = prior
            recorded = fingerprint if same_file else f"1:{'0' * 32}"
            ledger_path.write_text(json.dumps({"fingerprint": recorded, "failed_attempts": failed}))
            old = (recorded, failed)
            new = (fingerprint, failed + 1 if same_file else 1)

        worker(db, "record", "disk", fsize)

        after = repair._read_repair_ledger(db)
        assert after is not None, "the writer left a ledger its own reader cannot read"
        assert _count(after or None) in (old, new), (
            f"ledger {old} -> {new} cut at byte {fsize} read back as {after}")
        assert sorted(os.listdir(tmp)) in ([db.name], sorted([db.name, ledger_path.name])), (
            "a cut-short write left debris beside the database")


_PASS = st.one_of(
    st.tuples(st.sampled_from(["ledger", "disk"]), _FSIZE),
    st.tuples(st.sampled_from(["none", "killed"]), st.just(0)),
)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(passes=st.lists(_PASS, min_size=1, max_size=_LIMIT + 4))
@example(passes=[("none", 0), ("none", 0), ("ledger", 10), ("ledger", 10)])  # every later count tears
@example(passes=[("killed", 0)] * (_LIMIT + 1))  # dies before it can record the outcome
@example(passes=[("none", 0), ("none", 0), ("ledger", 200), ("ledger", 0)])
@example(passes=[("disk", 0)] * 2)
def test_repair_runs_at_most_the_budget_however_its_ledger_writes_are_cut_short(worker, template, passes):
    with tempfile.TemporaryDirectory() as tmp:
        db = _damaged_db(tmp, template)
        fingerprint = repair._db_fingerprint(db)
        ran = 0
        for fault, fsize in passes:
            ran += worker(db, "repair", fault, fsize)
            assert repair._db_fingerprint(db) == fingerprint, "the pass changed the file; the budget would reset"
            assert ran <= _LIMIT, f"repair ran {ran} times on one file under {passes}"
            ledger = repair._read_repair_ledger(db)
            if ledger is not None:
                assert ledger.get("failed_attempts", 0) >= ran, (
                    f"the ledger counts {ledger.get('failed_attempts', 0)} of {ran} attempts under {passes}")


_LEDGER_SHAPES = st.one_of(
    st.binary(max_size=120),
    st.integers(0, _LIMIT - 1).map(lambda n: json.dumps({"failed_attempts": n}).encode()),
    st.sampled_from([b"[]", b"null", b'{"fingerprint": 7, "failed_attempts": 0}']),
)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(cut=st.integers(0, 10_000), failed=st.integers(0, _LIMIT - 1))
@example(cut=0, failed=0)
def test_a_torn_ledger_counts_as_an_exhausted_budget(template, cut, failed):
    with tempfile.TemporaryDirectory() as tmp:
        db = _damaged_db(tmp, template)
        whole = json.dumps({"fingerprint": repair._db_fingerprint(db), "failed_attempts": failed}).encode()
        repair._repair_ledger_path(db).write_bytes(whole[:cut % len(whole)])
        assert repair._persistent_repair_attempts_exhausted(db)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(content=_LEDGER_SHAPES)
@example(content=b"{not json")
@example(content=b"\xff\xfe")
def test_a_ledger_that_is_not_a_whole_count_counts_as_an_exhausted_budget(template, content):
    with tempfile.TemporaryDirectory() as tmp:
        db = _damaged_db(tmp, template)
        repair._repair_ledger_path(db).write_bytes(content)
        assert repair._persistent_repair_attempts_exhausted(db)
