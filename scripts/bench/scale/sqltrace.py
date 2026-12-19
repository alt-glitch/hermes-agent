"""Every SQL statement a Python process runs, with its time and rows, for the scale benchmark.

Run a program under it (the rewrite's or `main`'s interpreter, unchanged code):

    python scripts/bench/scale/sqltrace.py <out.jsonl> -m hermes.rpc --stdio
    python scripts/bench/scale/sqltrace.py <out.jsonl> path/to/script.py args...

`sqlite3.connect` is wrapped (only in that process) so each connection is a `Traced` one: a statement's
time is its `execute` plus every fetch of its rows, measured on the thread that ran it. Lines are
written when the next statement starts on that connection, or at exit:
`{"t": wall-clock start, "mono": time.monotonic() at the start, "ms": time, "rows": n, "sql": text,
"args": first args (short), "db": file name}`.
The benchmark groups them by the wall-clock window of each action it drove; a test in another process windows
by "mono" (the wall clock can step backwards, as WSL's did by ~0.9 s in a run).

`analyse(events, db)` adds what each distinct statement does on the file (`EXPLAIN QUERY PLAN`):
a SCAN of `messages` or a FTS table with no index is a full scan.
"""

import atexit
import json
import os
import runpy
import sqlite3
import sys
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path

_lock = threading.Lock()
_out = None
_real_connect = sqlite3.connect


def _short(args: object) -> object:
    if isinstance(args, (list, tuple)):
        return [_short(a) for a in args[:12]]
    if isinstance(args, dict):
        return {k: _short(v) for k, v in list(args.items())[:12]}
    if isinstance(args, str):
        return args if len(args) <= 200 else args[:200] + "…"
    if isinstance(args, bytes):
        return f"<{len(args)} bytes>"
    return args


class _Event:
    __slots__ = ("args", "db", "done", "mono", "ms", "rows", "sql", "t")

    def __init__(self, sql: str, args: object, db: str) -> None:
        self.t, self.ms, self.rows, self.sql, self.args, self.db, self.done = time.time(), 0.0, 0, sql, args, db, False
        self.mono = time.monotonic()   # what a caller in another process windows by: the wall clock can step

    def emit(self) -> None:
        if self.done or _out is None:
            return
        self.done = True
        line = json.dumps({"t": self.t, "mono": self.mono, "ms": round(self.ms, 3), "rows": self.rows, "sql": self.sql,
                           "args": _short(self.args), "db": self.db, "pid": os.getpid()}, default=repr)
        with _lock:
            _out.write(line + "\n")


class TracedCursor(sqlite3.Cursor):
    _event: _Event | None = None

    def _begin(self, sql: str, args: object) -> None:
        if self._event is not None:
            self._event.emit()
        self._event = _Event(sql, args, getattr(self.connection, "_trace_name", "?"))

    def execute(self, sql, parameters=(), /):
        self._begin(sql, parameters)
        start = time.perf_counter()
        try:
            return super().execute(sql, parameters)
        finally:
            self._event.ms += (time.perf_counter() - start) * 1000
            if not self.description:
                self._event.emit()

    def executemany(self, sql, seq, /):
        seq = list(seq)
        self._begin(sql, seq[:1])
        start = time.perf_counter()
        try:
            return super().executemany(sql, seq)
        finally:
            self._event.ms += (time.perf_counter() - start) * 1000
            self._event.rows = len(seq)
            self._event.emit()

    def executescript(self, script, /):
        self._begin(script, ())
        start = time.perf_counter()
        try:
            return super().executescript(script)
        finally:
            self._event.ms += (time.perf_counter() - start) * 1000
            self._event.emit()

    def _timed(self, fetch, *args):
        start = time.perf_counter()
        try:
            out = fetch(*args)
        finally:
            if self._event is not None:
                self._event.ms += (time.perf_counter() - start) * 1000
        if self._event is not None:
            self._event.rows += len(out) if isinstance(out, list) else int(out is not None)
        return out

    def fetchone(self):
        return self._timed(super().fetchone)

    def fetchall(self):
        out = self._timed(super().fetchall)
        if self._event is not None:
            self._event.emit()
        return out

    def fetchmany(self, size=None):
        return self._timed(super().fetchmany, *(() if size is None else (size,)))

    def __next__(self):
        start = time.perf_counter()
        try:
            row = super().__next__()
        except StopIteration:
            if self._event is not None:
                self._event.ms += (time.perf_counter() - start) * 1000
                self._event.emit()
            raise
        if self._event is not None:
            self._event.ms += (time.perf_counter() - start) * 1000
            self._event.rows += 1
        return row

    def __del__(self):
        if self._event is not None:
            self._event.emit()


class Traced(sqlite3.Connection):
    _trace_name = "?"

    def cursor(self, factory=TracedCursor):
        return super().cursor(factory)

    def execute(self, sql, parameters=(), /):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, seq, /):
        return self.cursor().executemany(sql, seq)

    def executescript(self, script, /):
        return self.cursor().executescript(script)


_combined: dict[type, type] = {}


def _connect(database, *args, **kwargs):
    """Every connection a `Traced` one; a program's own connection class (`factory=`) keeps its behaviour."""
    if len(args) >= 4:
        args = list(args)
        own = args[3]
        args[3] = _combined.setdefault(own, type(f"Traced{own.__name__}", (Traced, own), {}))
    else:
        own = kwargs.get("factory", sqlite3.Connection)
        kwargs["factory"] = Traced if own is sqlite3.Connection else _combined.setdefault(
            own, type(f"Traced{own.__name__}", (Traced, own), {}))
    conn = _real_connect(database, *args, **kwargs)
    if isinstance(conn, Traced):
        conn._trace_name = Path(str(database).split("?")[0].removeprefix("file:")).name
    return conn


def install(path: str) -> None:
    global _out
    _out = open(path, "a", buffering=1, encoding="utf-8")  # noqa: SIM115 - lives for the process
    sqlite3.connect = _connect
    atexit.register(_out.flush)


# --- analysis -------------------------------------------------------------------------------------

def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def shape(sql: str) -> str:
    """One line per distinct statement: whitespace folded, `IN (?, ?, ...)` lists folded."""
    import re
    text = " ".join(sql.split())
    return re.sub(r"\(\s*\?(\s*,\s*\?)+\s*\)", "(?…)", text)


BIG = ("messages", "messages_fts", "messages_fts_trigram")


def plan(db: Path, sql: str, args: object) -> list[str]:
    if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
        return []
    conn = _real_connect(f"file:{db}?mode=ro", uri=True)
    try:
        params = args if isinstance(args, (list, dict)) else []
        if isinstance(params, list) and any(isinstance(a, str) and a.endswith("…") for a in params):
            return ["(args cut: no plan)"]
        return [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]
    except sqlite3.Error as error:
        return [f"(no plan: {error})"]
    finally:
        conn.close()


def full_scans(lines: Iterable[str]) -> list[str]:
    out = []
    for line in lines:
        words = line.split()
        if len(words) >= 2 and words[0] == "SCAN" and words[1] in BIG and "INDEX" not in line and "VIRTUAL" not in line:
            out.append(line)
    return out


def summarise(events: list[dict], db: Path | None = None) -> dict:
    """Count, time, the statements repeated per action (N+1), and full scans of big tables."""
    by = defaultdict(lambda: [0, 0.0, 0, None])
    for e in events:
        s = by[shape(e["sql"])]
        s[0] += 1
        s[1] += e["ms"]
        s[2] += e["rows"]
        s[3] = s[3] if s[3] is not None else e["args"]
    statements = []
    for sql, (n, ms, rows, args) in sorted(by.items(), key=lambda kv: -kv[1][1]):
        entry = {"n": n, "ms": round(ms, 2), "rows": rows, "sql": sql[:400]}
        if db is not None:
            scans = full_scans(plan(db, sql, args))
            if scans:
                entry["full_scan"] = scans
        statements.append(entry)
    return {"queries": len(events), "sql_ms": round(sum(e["ms"] for e in events), 2),
            "repeated": {s["sql"][:160]: s["n"] for s in statements if s["n"] >= 10},
            "full_scans": [s["sql"][:160] for s in statements if "full_scan" in s],
            "dbs": dict(Counter(e["db"] for e in events)),
            "top": statements[:12]}


def attribute(actions: list[dict], folder: Path, db: Path) -> list[dict]:
    """Each action (`{"action", "start", "end", ...}`, wall-clock seconds) with the statements started in its
    window, from every trace file in *folder*."""
    events = [e for f in sorted(folder.glob("*.jsonl")) for e in load(f)]
    out = []
    for a in actions:
        mine = [e for e in events if a["start"] <= e["t"] <= a["end"]]
        out.append({**a, **summarise(mine, db)})
    return out


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--attribute":
        # sqltrace.py --attribute <report.json> <trace folder> <state.db>: fill a report's actions in place.
        report_path, folder, db = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report["actions"] = attribute(report["actions"], folder, db)
        report_path.write_text(json.dumps(report, indent=1), encoding="utf-8")
        return
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    install(sys.argv[1])
    if sys.argv[2] == "-m":
        sys.argv = [sys.argv[3], *sys.argv[4:]]
        runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
    else:
        sys.argv = sys.argv[2:]
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
