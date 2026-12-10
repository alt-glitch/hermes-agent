"""Replay the persistence_authority counterexamples on the real baseline code (770108ef16).

Run inside the baseline environment (b.sh puts the baseline tree on PYTHONPATH and points
HERMES_HOME at BENCH_HOME). Every case gets fresh HERMES_HOME / HERMES_RUNTIME_DIR directories
under BENCH_HOME and drives the real persistence API in real child processes, one step per TLA+
action of the trace in chart-old/<Spec>/report.md.

    replay_old.py                 # every case
    replay_old.py fts repair      # named cases: fts, migration, repair, repair-surgery, busy-read, usage
                                  # (usage waits out the 60 s write patience: about 65 s)

Patched, and why (true externals only):
  * repair: a crash point. Path.write_text on the ledger file truncates, writes 10 bytes, then the
    process SIGKILLs itself (the death between truncate and last byte). For the surgery crash,
    repair._run_repair_strategies is replaced by a SIGKILL at the moment the strategies would start.
  * migration: a full disk. sqlite3.connect for state.db sets PRAGMA max_page_count to the file's
    current size, so any statement that needs a new page fails with SQLITE_FULL, as on a full disk.
  * busy-read / usage: the sibling process is a raw sqlite3 connection holding BEGIN EXCLUSIVE /
    BEGIN IMMEDIATE (what a VACUUM or a long write in another process holds), released on cue.
The last line is REPRODUCED: <invariants> (exit 0) or NOT REPRODUCED: <invariants> (exit 1).
"""

from __future__ import annotations

import logging
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = Path(os.environ["HERMES_HOME"])  # BENCH_HOME, via b.sh

CASES = {  # case -> ((invariant, old cfg), ...); the fts trace of the second cfg extends the first
    "fts": (("SearchMatchesProjection", "FtsSyncOld.cfg"), ("WritesKeepIndexAttached", "FtsSyncOld_Detach.cfg")),
    "migration": (("StampImpliesBackfilled", "MigrationOld.cfg"),),
    "repair": (("RepairAttemptsBounded", "RepairOld.cfg"),),
    "repair-surgery": (("RepairAttemptsBounded", "RepairOld_SurgeryCrash.cfg"),),
    "busy-read": (("BusyNeverReadsAsEmpty", "WriterOld_BusyRead.cfg"),),
    "usage": (("AckedWriteNeverLost", "WriterOld.cfg"),),
}


def say(text: str) -> None:
    print(text, flush=True)


def open_store(home: Path):
    import persistence_assembly as pa
    return pa, pa.open_persistence(pa.profile_scope(home=home), eager=True)


def capture_log(keywords: tuple[str, ...], level=logging.DEBUG) -> list[str]:
    seen: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record):
            msg = record.getMessage()
            if any(k in msg for k in keywords):
                seen.append(msg)

    log = logging.getLogger("hermes_state")
    log.setLevel(level)
    log.addHandler(Grab())
    return seen


# ── fts: FtsSyncOld (both cfgs share the trace prefix) ────────────────────────────────────────

def child_fts(home: Path) -> None:
    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import NewSession
    corrupt = capture_log(("FTS indexes remain corrupt",), logging.ERROR)
    pa, p = open_store(home)
    db = sqlite3.connect(home / "state.db")
    index = lambda: [r[0] for r in db.execute("SELECT id FROM messages_fts_trigram_docsize ORDER BY id")]
    view = lambda: [r[0] for r in db.execute("SELECT id FROM messages_fts_trigram_src ORDER BY id")]
    query = "报告已经"
    say("  Init: sessions.create(source='cli', model_config={'_delegate_from': 'parent'}) -- a delegate child, outside messages_fts_trigram_src")
    sid = p.sessions.create(NewSession(session_id="child-1", source="cli", model_config={"_delegate_from": "parent"}))
    mid = p.messages.append(sid, NewMessage(role="user", content="夜间报告已经完成"))
    say(f"  step 1 MessageAppended({mid}): messages.append('夜间报告已经完成') -> view={view()} index={index()}")
    p.sessions.patch_model_config(sid, {"_delegate_from": None})
    hits = [h.message_id for h in p.search.search_messages(query)]
    say(f"  step 2 SessionScopeChanged: sessions.patch_model_config(_delegate_from=None) -> view={view()} index={index()}")
    say(f"         search.search_messages({query!r}) -> {hits} while the projection holds {view()}")
    say(f"RESULT SearchMatchesProjection {hits != view()}")
    p.sessions.delete(sid, media_root=str(home / "media"))
    stale = db.execute("SELECT value FROM state_meta WHERE key='fts_stale'").fetchall()
    triggers = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'messages_fts%'")]
    say(f"  step 3 MessageDeleted({mid}): sessions.delete -> logged {corrupt[:1]!r}")
    say(f"         state_meta fts_stale={stale} FTS triggers left={triggers}")
    say(f"RESULT WritesKeepIndexAttached {bool(stale) and not triggers}")
    p.close()
    pa.close_all_stores()


# ── migration: MigrationOld ───────────────────────────────────────────────────────────────────

def migration_state(db: Path) -> str:
    c = sqlite3.connect(db)
    try:
        version = c.execute("SELECT version FROM schema_version").fetchone()[0]
        v33 = c.execute("SELECT COUNT(*) FROM sessions WHERE source='subagent' AND parent_session_id='P' "
                        "AND json_extract(model_config, '$._delegate_from') IS NULL").fetchone()[0]
        v34 = c.execute("SELECT COUNT(*) FROM sessions WHERE id='handed-off' "
                        "AND json_extract(model_config, '$._chat_adopted') IS NULL").fetchone()[0]
        return f"schema_version={version} v33_rows_pending={v33} v34_rows_pending={v34}"
    finally:
        c.close()


def child_migration(home: Path, phase: str) -> None:
    db = home / "state.db"
    if phase == "make":
        from persistence.conversation.sessions import NewSession
        pa, p = open_store(home)
        p.sessions.create(NewSession(session_id="P", source="cli"))
        p.close()
        pa.close_all_stores()
        c = sqlite3.connect(db, isolation_level=None)
        c.execute("BEGIN")
        for i in range(400):  # v33: subagent rows that lost _delegate_from
            c.execute("INSERT INTO sessions (id, source, started_at, parent_session_id) VALUES (?, 'subagent', 0, 'P')",
                      (f"child-{i:04d}",))
        # v34: a markerless subagent row a user handed off
        c.execute("INSERT INTO sessions (id, source, created_source, started_at, handoff_state) "
                  "VALUES ('handed-off', 'telegram', 'subagent', 0, 'completed')")
        c.execute("UPDATE schema_version SET version = 32")
        c.execute("COMMIT")
        c.execute("VACUUM")
        c.close()
        say(f"  Init: a store left by the v32 release -> {migration_state(db)}")
        return
    skipped = capture_log(("data migration skipped",))
    if phase == "open-full":
        real_connect = sqlite3.connect

        def connect(path, *args, **kwargs):
            conn = real_connect(path, *args, **kwargs)
            if str(path).endswith("state.db") and not kwargs.get("uri"):
                conn.execute("PRAGMA max_page_count = 1")  # clamps to the current size: no free space
            return conn

        sqlite3.connect = connect
    pa, p = open_store(home)
    p.close()
    pa.close_all_stores()
    if phase == "open-full":
        say("  step 1 StoreOpens: open_persistence(eager=True) on a disk with no free space beyond the file")
        say(f"  step 2 BackfillFaultSwallowed: v33 UPDATE (400 rows grow, needs new pages) -> logged {skipped!r}")
        say("  step 3 BackfillCommits: v34 UPDATE (one row, grows in place) commits")
        say(f"  step 4 VersionStamped: UPDATE schema_version; after this open: {migration_state(db)}")
    else:
        say(f"  next open, disk free again: open_persistence(eager=True) -> {migration_state(db)} migrations logged {skipped!r}")
        version, v33 = migration_state(db).split()[:2]
        say(f"RESULT StampImpliesBackfilled {version.endswith('=35') and not v33.endswith('=0')}")


# ── repair: RepairOld (ledger tear) and RepairOld_SurgeryCrash ────────────────────────────────

def child_repair(home: Path, phase: str) -> None:
    db = home / "state.db"
    if phase == "make":
        from persistence.conversation.messages import NewMessage
        from persistence.conversation.sessions import NewSession
        pa, p = open_store(home)
        sid = p.sessions.create(NewSession(session_id="s1", source="cli"))
        for i in range(300):
            p.messages.append(sid, NewMessage(role="user", content=f"message number {i} " + "x" * 200))
        p.close()
        pa.close_all_stores()
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=delete")
        root = c.execute("SELECT rootpage FROM sqlite_master WHERE name='messages'").fetchone()[0]
        page_size = c.execute("PRAGMA page_size").fetchone()[0]
        c.close()
        data = bytearray(db.read_bytes())
        off = (root - 1) * page_size
        assert data[off] == 5, "messages root is not an interior page"
        cell = int.from_bytes(data[off + 12:off + 14], "big")
        leaf = int.from_bytes(data[off + cell:off + cell + 4], "big")
        data[(leaf - 1) * page_size + 200:(leaf - 1) * page_size + 3000] = b"\xa5" * 2800  # b-tree page damage
        db.write_bytes(bytes(data))
        say(f"  Init: state.db with 300 messages, leaf page {leaf} of `messages` overwritten (damage no strategy heals)")
        return
    from persistence.sqlite._state import repair
    ran = capture_log(("could not recover",), logging.ERROR)
    if phase == "crash-ledger":
        real_write_text = Path.write_text

        def torn_write_text(self, text, *args, **kwargs):
            if self.name.endswith(".repair-attempts.json"):
                with open(self, "w", encoding="utf-8") as fh:  # write_text opens with O_TRUNC
                    fh.write(text[:10])
                    fh.flush()
                say(f"         surgery ran: {bool(ran)}; Path.write_text truncated the ledger, wrote {text[:10]!r}, process dies")
                os.kill(os.getpid(), signal.SIGKILL)
            return real_write_text(self, text, *args, **kwargs)

        Path.write_text = torn_write_text
    if phase == "crash-surgery":
        def die(*_args, **_kwargs):
            say("         scratch copy staged, strategies starting: process dies")
            os.kill(os.getpid(), signal.SIGKILL)

        repair._run_repair_strategies = die
    report = repair.repair_state_db_schema(db)
    ledger = repair._repair_ledger_path(db)
    raw = ledger.read_text() if ledger.exists() else None
    surgery = bool(ran)
    say(f"         repaired={report['repaired']} surgery ran={surgery} error={str(report['error'])[:70]!r}")
    say(f"         ledger now {raw}")
    say(f"SURGERY {surgery}")


def run_repair_case(home: Path, crash_phase: str, crash_action: str) -> bool:
    child(home, "repair", "make")
    attempts = 0
    passes = [("pass", "ProcessOpensDamagedStore, RepairStarts, StrategiesFail, LedgerWritten")] * 2
    passes += [(crash_phase, f"ProcessOpensDamagedStore, RepairStarts, {crash_action}")]
    passes += [("pass", "ProcessOpensDamagedStore, RepairStarts")]
    for n, (phase, actions) in enumerate(passes, 1):
        say(f"  process start {n} ({actions}): repair_state_db_schema(state.db)")
        out = child(home, "repair", phase)
        if "SURGERY True" in out or (phase != "pass" and "process dies" in out):
            attempts += 1
    say(f"  surgeries run on one unchanged damaged file: {attempts} (budget _MAX_PERSISTENT_REPAIR_ATTEMPTS = 3)")
    return attempts > 3


# ── busy-read and usage: WriterOld ────────────────────────────────────────────────────────────

SIBLING = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=30)
c.execute(sys.argv[2])
print('held', flush=True)
sys.stdin.readline()
c.execute('ROLLBACK')
print('released', flush=True)
"""


def sibling(db: Path, begin: str) -> subprocess.Popen:
    proc = subprocess.Popen([sys.executable, "-c", SIBLING, str(db), begin],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


def release(proc: subprocess.Popen) -> None:
    proc.stdin.write("go\n")
    proc.stdin.flush()
    proc.stdout.readline()
    proc.wait()


def child_busy_read(home: Path) -> None:
    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import NewSession
    (home / "config.yaml").write_text("database:\n  journal_mode: delete\n")
    pa, p = open_store(home)
    db = home / "state.db"
    sid = p.sessions.create(NewSession(session_id="s1", source="cli"))
    p.messages.append(sid, NewMessage(role="user", content="deploy the staging cluster"))
    mode = sqlite3.connect(db).execute("PRAGMA journal_mode").fetchone()[0]
    say(f"  Init: journal_mode={mode} (database.journal_mode: delete), one message 'deploy the staging cluster'")
    sib = sibling(db, "BEGIN EXCLUSIVE")
    say("  step 1 SiblingTakesExclusiveLock: another process holds BEGIN EXCLUSIVE on state.db")
    started = time.monotonic()
    hits = [h.message_id for h in p.search.search_messages("staging")]
    say(f"  step 2 CallerSearches: search.search_messages('staging')")
    say(f"  step 3-4 SearchHitsBusy, SearchGivesUp: returned {hits} after {time.monotonic() - started:.1f}s (read busy timeout 5s)")
    release(sib)
    after = [h.message_id for h in p.search.search_messages("staging")]
    say(f"  sibling released: the same search -> {after}")
    say(f"RESULT BusyNeverReadsAsEmpty {hits == [] and after != []}")
    p.close()
    pa.close_all_stores()


def child_usage(home: Path) -> None:
    from persistence.conversation.sessions import NewSession
    from persistence.conversation.usage import TokenCounts, UsageDelta
    dropped = threading.Event()
    lines: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record):
            msg = record.getMessage()
            if "async token accounting" in msg:
                lines.append(msg)
                dropped.set()

    logging.getLogger("hermes_state").addHandler(Grab())
    pa, p = open_store(home)
    db = home / "state.db"
    sid = p.sessions.create(NewSession(session_id="s1", source="cli"))
    calls = lambda: sqlite3.connect(db).execute("SELECT api_call_count FROM sessions WHERE id='s1'").fetchone()[0]
    p.usage.queue_usage(sid, UsageDelta(tokens=TokenCounts(input_tokens=100), api_call_count=1))
    p.usage.flush_usage()
    say(f"  Init: one API call accounted, sessions.api_call_count={calls()}")
    sib = sibling(db, "BEGIN IMMEDIATE")
    say("  step 1 SiblingTakesWriteLock: another process holds BEGIN IMMEDIATE (the WAL write lock)")
    p.usage.queue_usage(sid, UsageDelta(tokens=TokenCounts(input_tokens=100), api_call_count=1))
    say("  step 2 CallerQueuesUsage: usage.queue_usage(api_call_count=1) returned; the delta is accepted")
    started = time.monotonic()
    dropped.wait(timeout=180)
    say(f"  step 3 WriterHitsBusy: the token writer retried BEGIN IMMEDIATE for {time.monotonic() - started:.0f}s")
    say(f"  step 4 WriterGivesUp: logged {lines[:1]!r}"[:330])
    release(sib)
    flushed = p.usage.flush_usage(timeout=30)
    say(f"  sibling released: usage.flush_usage() -> {flushed}; sessions.api_call_count={calls()} (2 calls were accepted)")
    say(f"RESULT AckedWriteNeverLost {bool(lines) and calls() == 1}")
    p.close()
    pa.close_all_stores()


# ── orchestration ─────────────────────────────────────────────────────────────────────────────

def child(home: Path, role: str, *args: str) -> str:
    env = dict(os.environ, HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home.parent / (home.name + "-runtime")))
    proc = subprocess.run([sys.executable, str(HERE), "--child", role, str(home), *args],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for line in proc.stdout.splitlines():
        if not line.startswith(("RESULT ", "SURGERY ")):
            say(line)
    if proc.returncode not in (0, -signal.SIGKILL):
        say(f"  child {role} {' '.join(args)} failed ({proc.returncode}):\n" + proc.stderr[-1500:])
    return proc.stdout


def result(out: str, invariant: str) -> bool:
    return f"RESULT {invariant} True" in out


def run_case(name: str) -> dict[str, bool]:
    home = ROOT / name / "home"
    home.mkdir(parents=True, exist_ok=True)
    say(f"== {name}: " + "; ".join(f"{cfg} -> {inv}" for inv, cfg in CASES[name]))
    if name == "migration":
        child(home, "migration", "make")
        child(home, "migration", "open-full")
        out = child(home, "migration", "open")
    elif name in ("repair", "repair-surgery"):
        crash = ("crash-ledger", "StrategiesFail, CrashMidLedgerWrite") if name == "repair" else (
            "crash-surgery", "CrashDuringSurgery")
        out = f"RESULT RepairAttemptsBounded {run_repair_case(home, *crash)}"
    else:
        out = child(home, name)
    verdicts = {f"{inv} ({cfg})": result(out, inv) for inv, cfg in CASES[name]}
    for key, ok in verdicts.items():
        say(f"   {key}: {'reproduced' if ok else 'NOT reproduced'}")
    return verdicts


def main(argv: list[str]) -> int:
    if argv[:1] == ["--child"]:
        role, home, rest = argv[1], Path(argv[2]), argv[3:]
        {"fts": lambda: child_fts(home),
         "migration": lambda: child_migration(home, rest[0]),
         "repair": lambda: child_repair(home, rest[0]),
         "busy-read": lambda: child_busy_read(home),
         "usage": lambda: child_usage(home)}[role]()
        return 0
    outcomes: dict[str, bool] = {}
    for name in argv or list(CASES):
        outcomes.update(run_case(name))
    good = [key for key, ok in outcomes.items() if ok]
    bad = [key for key, ok in outcomes.items() if not ok]
    if bad:
        say(f"NOT REPRODUCED: {', '.join(bad)}" + (f" (reproduced: {', '.join(good)})" if good else ""))
        return 1
    say(f"REPRODUCED: {', '.join(good)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
