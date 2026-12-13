#!/usr/bin/env python3
"""Drive a terminal UI in a 120x40 pty on a home's sessions and print numbers only (JSON lines).

    terminal_bench.py --target repl --target tui-old --home HOME [--session largest|median|ID]
                      [--other second|ID] [--runs 5] [--work DIR]

Each run is a fresh copy of HOME's `state.db` (brought to this tree's schema once, before any run)
with a config that points the model at `tests/e2e/fake_provider.py`. The `main-*` targets run
`main`'s own install through `b.sh` (`--b-sh`, `--main-hermes`) on their own copy, brought to
`main`'s schema once by `main` itself, with the same config; `main-tui` needs `main`'s Ink TUI built
from a copy (`--main-tui-dir`, the `ui-tui` directory holding `dist/entry.js`). Several `--target`s
alternate run by run. One line per run, then one summary line: per number, [median, min, max] over the runs,
and the load average before and after.

What a run measures, in order:
- launch: a bare start: to the first frame, and to the target's ready marker; then typing;
- typing: `--type-text` typed into the composer one key at a time, then as many Backspaces: per key,
  the key written to the output going quiet for 15 ms (any write counts here, `tick_bytes` aside),
  p50/p95/max, keys that drew nothing within 1 s, CPU s of the tree, bytes;
- open: a start that opens the session: to the marker; RSS of the UI and of its process tree; typing;
- scroll: PageUp until a press draws nothing (the top) or `--max-pages`, then as many PageDown:
  per-key latency p50/p95/max (key written to the output going quiet for 15 ms), CPU s, bytes;
  then RSS of the UI and of the tree (`rss_after_scroll`);
- resize: 80x30, 160x50, back to 120x40 with the whole transcript: ms each to quiet;
- search: the target's search for a word from the session's first third, to quiet;
- switch: to the other large session and back, to quiet (250 ms);
- sessions: the session list, to quiet (250 ms), and its bytes;
- stream: a long reply streamed at `--tokens-per-s` into the open transcript: from the request
  reaching the model for the reply's length plus one second, CPU % of the UI and of the tree, bytes/s.
An action a target cannot do is null, its reason under "null". Writes smaller than a target's
`tick_bytes` (a clock or spinner) count as bytes but never as a frame.

"The tree" is every process under the pty's child plus every process started with the run's
HERMES_HOME and those under it: a gateway daemon the UI spawned and detached (`main` runs turns in
one) counts, and is stopped when the run ends.
"""

import argparse
import fcntl
import importlib.util
import json
import os
import pty
import re
import select
import shutil
import sqlite3
import statistics
import struct
import sys
import tempfile
import termios
import time
from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parents[2]
COLS, ROWS = 120, 40
TICK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
CHARS_PER_TOKEN = 4
CHUNK_CHARS = 7  # the fake provider's text delta size
# Session text must never leave the machine: anything but the local fake provider meets a dead proxy.
DEAD = "http://127.0.0.1:9"
NO_NETWORK = {"HTTP_PROXY": DEAD, "HTTPS_PROXY": DEAD, "ALL_PROXY": DEAD, "NO_PROXY": "127.0.0.1,localhost"}

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None


@dataclass(frozen=True, slots=True)
class Target:
    """How to start a terminal UI and what to type for each action. `{hermes}` is this tree's
    `hermes`; `{session}`, `{other}` and `{text}` are filled in. An action left None is not
    something the target can do; `unsupported` says why."""

    argv: tuple[str, ...]
    open_args: tuple[str, ...]
    ready: bytes                         # a regex the target draws once it takes input
    first_frame: bytes | None = None     # a regex for the first frame; None: the first byte
    env: Mapping[str, str] = field(default_factory=dict)
    ui_comm: str | None = None           # how the UI process's name starts (`node-MainThread`); None: the pty's child
    page_up: str | None = "\x1b[5~"
    page_down: str | None = "\x1b[6~"
    search: str | None = None
    search_close: str = "\x1b"
    switch: str | None = "/resume {other}\r"
    sessions: str | None = None
    sessions_close: str = "\x1b"
    send: str = "{text}\r"
    quit: str = "/quit\r"
    tick_bytes: int = 0
    main: bool = False                   # main's install through b.sh, on a home in main's schema
    unsupported: Mapping[str, str] = field(default_factory=dict)


MAIN_REPL = Target(
    argv=("{main_hermes}",), open_args=("--resume", "{session}"), ready="\u276f ".encode(),  # the prompt's arrow
    page_up=None, page_down=None, sessions="/resume\r", sessions_close="", tick_bytes=64, main=True,
    unsupported={
        "scroll": "prints the transcript into the terminal's own scrollback; the app has no viewport to page",
        "search": "no search within a session",
    })
MAIN_TUI = Target(
    argv=("{main_hermes}", "--tui"), open_args=("--resume", "{session}"), ready=rb"MAIN_TUI_READY",
    first_frame=rb"\x1b\[\?1049h[\s\S]*?\x1b\[\d+;\d+H", ui_comm="node", sessions="\x18", tick_bytes=64,
    env={"HERMES_TUI_DIR": "{main_tui_dir}"}, main=True,
    unsupported={"search": "no search within a session"})

TARGETS: dict[str, Target] = {
    # This tree's prompt_toolkit REPL: the transcript is printed into the terminal's scrollback.
    "repl": Target(
        argv=("{hermes}",), open_args=("--resume", "{session}"), ready=b"\xe2\x98\xa4 ",  # the status line's caduceus
        page_up=None, page_down=None, sessions="/resume\r", sessions_close="", tick_bytes=64,
        unsupported={
            "scroll": "prints the transcript into the terminal's own scrollback; the app has no viewport to page",
            "search": "no search within a session (`/resume search` finds sessions, not text in one)",
        }),
    # This tree's `apps/tui` (`hermes --tui`): alternate screen, status line says `ready`.
    "tui-old": Target(
        argv=("{hermes}", "--tui"), open_args=("--resume", "{session}"), ready=rb"\x1b\[[0-9;]*mready",
        first_frame=rb"\x1b\[\?1049h[\s\S]*?\x1b\[\d+;\d+H", ui_comm="node", sessions="\x18", tick_bytes=64,
        unsupported={"search": "no search within a session"}),
    # The new terminal UI (bare `hermes`); ready when the status line's dot turns solid, i.e. the backend answered.
    "terminal": Target(
        argv=("{hermes}",), open_args=("--resume", "{session}"), ready="\u25cf ".encode(),
        ui_comm="node", sessions="\x18", tick_bytes=64, search="\x06{text}"),  # Ctrl+F: find in the session
    # main's bare `hermes`: the classic prompt_toolkit REPL (`cli.py`).
    "main-repl": MAIN_REPL,
    # main's `hermes --tui`: the Ink TUI (`ui-tui/`), built from a copy (`--main-tui-dir`).
    "main-tui": MAIN_TUI,
}


# --- the pty -----------------------------------------------------------------------------------------

QUERIES = re.compile(rb"\x1b\[6n|\x1b\[0?c|\x1b\]11;\?|\x1b\]10;\?|\x1b\[\?u")


def _answers(data: bytes, new: int = 0) -> bytes:
    """What a terminal answers to the queries a UI makes at start, in the order they were asked (a
    UI that fences OSC 11 with DA1 stops reading at the DA1 reply; a reply after it is typed text).
    Only queries ending after byte *new* are answered (the bytes before it were seen last read)."""
    replies = {b"\x1b[6n": f"\x1b[{ROWS};1R".encode(), b"\x1b]11;?": b"\x1b]11;rgb:0000/0000/0000\x1b\\",
               b"\x1b]10;?": b"\x1b]10;rgb:ffff/ffff/ffff\x1b\\", b"\x1b[?u": b"\x1b[?0u"}
    return b"".join(replies.get(m.group(0), b"\x1b[?62;22c") for m in QUERIES.finditer(data) if m.end() > new)


class Pty:
    """A process in a pseudo-terminal: what it wrote, when, and the processes under it."""

    def __init__(self, argv: list[str], env: Mapping[str, str], cwd: Path, tick_bytes: int, keep: int) -> None:
        self.home = str(cwd)
        self.start = time.perf_counter()
        self.tick_bytes = tick_bytes
        self.keep = keep  # bytes of output kept for markers and `--dump`
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(cwd)
            _winsize(0, ROWS, COLS)
            os.execvpe(argv[0], argv, dict(env))
        self.pid, self.fd = pid, fd
        _winsize(fd, ROWS, COLS)
        self.out = bytearray()
        self.total = 0
        self.closed = False
        self.last_frame = self.start

    def pump(self, timeout: float) -> int:
        """Read what is there within *timeout*; the number of bytes, -1 once the process is gone."""
        if self.closed:
            return -1
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return 0
        try:
            data = os.read(self.fd, 1 << 16)
        except OSError:
            data = b""
        if not data:
            self.closed = True
            return -1
        tail = bytes(self.out[-16:]) + data
        self.out += data
        del self.out[:-self.keep]
        self.total += len(data)
        if len(data) > self.tick_bytes:
            self.last_frame = time.perf_counter()
        if reply := _answers(tail, len(tail) - len(data)):  # only queries that end in this read
            os.write(self.fd, reply)
        return len(data)

    def wait_for(self, pattern: bytes, limit: float, since: int = 0) -> float | None:
        """Seconds from start until *pattern* is in the output written after byte *since*."""
        compiled = re.compile(pattern)
        deadline = time.perf_counter() + limit
        base = self.total - len(self.out)
        while time.perf_counter() < deadline:
            if compiled.search(self.out, max(0, since - base)):
                return time.perf_counter() - self.start
            if self.pump(0.01) == -1:
                return None
        return None

    def settle(self, quiet: float = 0.015, limit: float = 10.0) -> float:
        """Read until no frame for *quiet* s; the time of the last frame."""
        deadline = time.perf_counter() + limit
        while time.perf_counter() < deadline:
            if self.pump(quiet / 3) == -1:
                break
            if time.perf_counter() - self.last_frame >= quiet:
                break
        return self.last_frame

    def press(self, keys: str, quiet: float = 0.015, first: float = 0.5,
              limit: float = 10.0) -> tuple[float | None, int]:
        """Write *keys*; ms until the output went quiet (None: nothing drawn within *first* s), bytes."""
        sent, before = time.perf_counter(), self.total
        self.last_frame = sent
        os.write(self.fd, keys.encode())
        while time.perf_counter() < sent + first and self.last_frame == sent:
            if self.pump(0.005) == -1:
                break
        if self.last_frame == sent:
            return None, self.total - before
        return (self.settle(quiet, limit) - sent) * 1000, self.total - before

    def type(self, keys: str) -> None:
        """Write *keys* and let the echo settle (not measured). At least 100 ms pass, so a lone Escape
        is not read with the next key as Alt+key."""
        os.write(self.fd, keys.encode())
        self.last_frame = time.perf_counter()
        self.settle(0.1, 5.0)

    def resize(self, cols: int, rows: int) -> float:
        sent = time.perf_counter()
        self.last_frame = sent
        _winsize(self.fd, rows, cols)
        while time.perf_counter() < sent + 2 and self.last_frame == sent:
            if self.pump(0.005) == -1:
                break
        return (self.settle() - sent) * 1000

    def family(self) -> list[int]:
        """The pty's tree and every process started with this run's home, with theirs."""
        return family(self.pid, self.home)

    def close(self, keys: str, dump: Path | None = None) -> None:
        if not self.closed and keys:
            with suppress(OSError):
                os.write(self.fd, keys.encode())
        deadline = time.perf_counter() + 5
        while time.perf_counter() < deadline:
            self.pump(0.05)
            done, _ = os.waitpid(self.pid, os.WNOHANG)
            if done:
                break
        else:
            for pid in reversed(tree(self.pid)):
                _kill(pid)
            os.waitpid(self.pid, 0)
        # A daemon the UI left behind on this home (main's idle-exit gateway) ends with the run.
        for pid in reversed(family(self.pid, self.home)):
            if pid != self.pid:
                _kill(pid)
        os.close(self.fd)
        if dump is not None:
            dump.write_bytes(self.out)


def _winsize(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _kill(pid: int) -> None:
    with suppress(ProcessLookupError):
        os.kill(pid, 9)


# --- processes ---------------------------------------------------------------------------------------

def _stat(pid: int) -> list[str] | None:
    try:
        with open(f"/proc/{pid}/stat") as f:
            head, rest = f.read().rsplit(")", 1)
    except OSError:
        return None
    return [head.split("(", 1)[1], *rest.split()]


def tree(root: int) -> list[int]:
    """*root* and every process under it, parents first."""
    children: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit() and (fields := _stat(int(entry))) is not None:
            children.setdefault(int(fields[2]), []).append(int(entry))
    out, todo = [], [root]
    while todo:
        pid = todo.pop(0)
        out.append(pid)
        todo += sorted(children.get(pid, []))
    return out


def on_home(home: str) -> list[int]:
    """Processes whose environment names *home* as HERMES_HOME."""
    needle = f"HERMES_HOME={home}".encode()
    out = []
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                with open(f"/proc/{entry}/environ", "rb") as f:
                    if needle in f.read().split(b"\0"):
                        out.append(int(entry))
            except OSError:
                pass
    return out


def family(root: int, home: str) -> list[int]:
    """*root*'s tree and the trees of the processes on *home* (a detached daemon included), once each."""
    out = tree(root)
    for pid in sorted(on_home(home)):
        if pid not in out:
            out += [p for p in tree(pid) if p not in out]
    return out


def ui_pid(root: int, comm: str | None) -> int:
    if comm is None:
        return root
    return next((pid for pid in tree(root) if (f := _stat(pid)) is not None and f[0].startswith(comm)), root)


def cpu_s(pids: list[int]) -> float:
    total = 0
    for pid in pids:
        if (fields := _stat(pid)) is not None:
            total += int(fields[12]) + int(fields[13])
    return total / TICK


def rss_kb(pids: list[int]) -> int:
    total = 0
    for pid in pids:
        try:
            with open(f"/proc/{pid}/statm") as f:
                total += int(f.read().split()[1]) * PAGE // 1024
        except OSError:
            pass
    return total


# --- homes -------------------------------------------------------------------------------------------

def template(home: Path, work: Path) -> Path:
    """HOME's `state.db` copied once, brought to this tree's schema (so no run pays the upgrade) and
    its sessions routed to the stand-in model."""
    from hermes.store import open_state

    out = work / "template"
    out.mkdir(parents=True)
    source = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    target = sqlite3.connect(out / "state.db")
    source.backup(target)
    source.close()
    target.close()
    db = open_state(out)
    # Every session's stored route becomes the stand-in model's, so a resumed turn goes to it.
    db.write(lambda conn: conn.execute("UPDATE sessions SET model = 'fake-model', model_config = NULL,"
                                       " billing_provider = 'custom', billing_base_url = NULL"))
    db.close()
    shutil.rmtree(out / "backups", ignore_errors=True)
    return out


def template_main(home: Path, work: Path, plan_main: MainInstall) -> Path:
    """HOME's `state.db` copied once for `main`, its sessions routed to the stand-in model, and
    brought to `main`'s schema by `main` itself (`hermes sessions list`), so no run pays it."""
    out = work / "template-main"
    out.mkdir(parents=True)
    source = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    target = sqlite3.connect(out / "state.db")
    source.backup(target)
    source.close()
    columns = {row[1] for row in target.execute("PRAGMA table_info(sessions)")}
    route = {"model": "'fake-model'", "model_config": "NULL", "billing_provider": "'custom'",
             "billing_base_url": "NULL"}
    sets = ", ".join(f"{name} = {value}" for name, value in route.items() if name in columns)
    if sets:
        target.execute(f"UPDATE sessions SET {sets}")
        target.commit()
    target.close()
    write_config(out, 9)
    env = {**os.environ, "BENCH_HOME": str(out), "BENCH_CWD": str(out), **NO_NETWORK}
    pid = os.fork()
    if pid == 0:
        devnull = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(devnull, fd)
        os.execvpe(plan_main.b_sh, [plan_main.b_sh, plan_main.hermes, "sessions", "list"], env)
    os.waitpid(pid, 0)
    for leftover in reversed(on_home(str(out))):
        _kill(leftover)
    conn = sqlite3.connect(out / "state.db")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    for child in list(out.iterdir()):
        if child.name != "state.db":
            if child.is_dir() and not child.is_symlink():
                _remove(child)
            else:
                child.unlink(missing_ok=True)
    return out


def pick(db: Path, which: str) -> str:
    """`largest`, `second` (largest), `median` (by message count), or an id as given."""
    if which not in ("largest", "second", "median"):
        return which
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = [r[0] for r in conn.execute("SELECT session_id FROM messages GROUP BY session_id ORDER BY count(*)")]
    finally:
        conn.close()
    return {"largest": rows[-1], "second": rows[-2], "median": rows[len(rows) // 2]}[which]


def search_word(db: Path, session: str) -> str:
    """A word of eight letters or more from a user message in the session's first third (never printed)."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = [r[0] or "" for r in conn.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'user'"
                                                  " ORDER BY id", (session,))]
    finally:
        conn.close()
    for text in rows[: max(1, len(rows) // 3)] + rows:
        if found := re.search(r"\b[A-Za-z]{8,20}\b", text):
            return found.group(0)
    return "session"


@contextmanager
def run_home(tmpl: Path, work: Path, port: int) -> Generator[Path]:
    """A fresh copy of the template with a config whose model is the fake provider; removed after."""
    home = Path(tempfile.mkdtemp(prefix="run-", dir=work))
    shutil.copytree(tmpl, home, symlinks=True, dirs_exist_ok=True)
    write_config(home, port)
    try:
        yield home
    finally:
        _remove(home)


def write_config(home: Path, port: int) -> None:
    """The one config both sides read: the model is the stand-in provider on *port*."""
    (home / "config.yaml").write_text(
        "model:\n  provider: custom\n  default: fake-model\n"
        f"  base_url: http://127.0.0.1:{port}/v1\n"
        "compression:\n  enabled: false\n"
        "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-bench\n")


def reply_text(chars: int) -> str:
    """A long markdown answer: paragraphs, a list, a code fence."""
    words = ("the", "stream", "renders", "each", "delta", "into", "the", "open", "message", "while", "the",
             "transcript", "above", "stays", "put")
    parts: list[str] = []
    n = 0
    while sum(map(len, parts)) < chars:
        n += 1
        sentence = " ".join(words[(n + i) % len(words)] for i in range(12)).capitalize() + ". "
        parts.append(sentence * 3 + "\n\n" if n % 5 else f"- item {n}: {sentence}\n```python\nprint({n})\n```\n\n")
    return "".join(parts)[:chars]


def provider() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fake_provider", REPO / "tests" / "e2e" / "fake_provider.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- one run -----------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class MainInstall:
    """`main`'s install: `b.sh` (its environment), its `hermes`, and its Ink TUI built from a copy."""

    b_sh: str
    hermes: str
    tui_dir: str


@dataclass(frozen=True, slots=True)
class Plan:
    hermes: str
    template: Path
    main: MainInstall
    main_template: Path | None
    type_text: str
    work: Path
    session: str | None
    other: str | None
    word: str
    max_pages: int
    stream_s: float
    tokens_per_s: float
    dump: Path | None


def spawn(target: Target, plan: Plan, home: Path, args: tuple[str, ...]) -> Pty:
    fill = {"hermes": plan.hermes, "main_hermes": plan.main.hermes, "main_tui_dir": plan.main.tui_dir,
            "session": plan.session or "", "other": plan.other or ""}
    argv = [part.format(**fill) for part in target.argv + args]
    env = {**os.environ, **{k: v.format(**fill) for k, v in target.env.items()}, "HERMES_HOME": str(home),
           "TERM": "xterm-256color", "COLUMNS": str(COLS), "LINES": str(ROWS), **NO_NETWORK}
    if target.main:  # b.sh sets main's environment, HERMES_HOME from BENCH_HOME and the cwd from BENCH_CWD
        argv = [plan.main.b_sh, *argv]
        env |= {"BENCH_HOME": str(home), "BENCH_CWD": str(home)}
    return Pty(argv, env, home, target.tick_bytes, 1 << 30 if plan.dump else 400_000)


def typing(term: Pty, text: str) -> dict[str, Json]:
    """*text* typed into the composer key by key, then erased with as many Backspaces: per key, ms
    from the write to the output going quiet for 15 ms. Any write counts as the echo here."""
    pids = term.family()
    cpu0, bytes0 = cpu_s(pids), term.total
    tick, term.tick_bytes = term.tick_bytes, 0
    out: dict[str, Json] = {}
    every: list[float] = []
    try:
        for name, keys in (("type", list(text)), ("erase", ["\x7f"] * len(text))):
            latencies: list[float] = []
            for key in keys:
                ms, _ = term.press(key, first=1.0)
                if ms is not None:
                    latencies.append(ms)
            out[name] = _percentiles(latencies) | {"silent": len(keys) - len(latencies)}
            every += latencies
        term.settle(0.2, 5)
    finally:
        term.tick_bytes = tick
    return out | {"all": _percentiles(every), "cpu_s": round(cpu_s(pids) - cpu0, 2), "bytes": term.total - bytes0}


def _percentiles(values: list[float]) -> dict[str, Json]:
    values = sorted(values)
    n = len(values)
    return {"keys": n, "p50_ms": _round(values[n // 2]) if n else None,
            "p95_ms": _round(values[min(n - 1, int(n * 0.95))]) if n else None,
            "max_ms": _round(values[-1]) if n else None}


def launch(target: Target, plan: Plan, home: Path) -> dict[str, Json]:
    term = spawn(target, plan, home, ())
    try:
        first = term.wait_for(target.first_frame or rb"[\s\S]", 60)
        ready = term.wait_for(target.ready, 60)
        term.settle(0.3, 10)
        pids = term.family()
        rss = {"rss_ui_kb": rss_kb([ui_pid(term.pid, target.ui_comm)]), "rss_tree_kb": rss_kb(pids),
               "processes": len(pids)}
        keys = typing(term, plan.type_text) if ready is not None else None
    finally:
        term.close(target.quit, _dump(plan, "launch"))
    return {"first_frame_ms": _ms(first), "ready_ms": _ms(ready), **rss, "typing": keys}


def series(term: Pty, keys: str, count: int, *, until_still: bool) -> dict[str, Json]:
    pids = term.family()
    cpu0, bytes0, wall0 = cpu_s(pids), term.total, time.perf_counter()
    latencies: list[float] = []
    for _ in range(count):
        ms, _ = term.press(keys)
        if ms is None and until_still:
            break
        latencies.append(ms or 0.0)
    latencies.sort()
    n = len(latencies)
    return {"presses": n, "p50_ms": _round(latencies[n // 2]) if n else None,
            "p95_ms": _round(latencies[min(n - 1, int(n * 0.95))]) if n else None,
            "max_ms": _round(latencies[-1]) if n else None, "cpu_s": round(cpu_s(pids) - cpu0, 2),
            "bytes": term.total - bytes0, "wall_s": round(time.perf_counter() - wall0, 2)}


def scroll(term: Pty, target: Target, plan: Plan) -> Json:
    assert target.page_up is not None and target.page_down is not None
    up = series(term, target.page_up, plan.max_pages, until_still=True)
    presses = up["presses"]
    assert isinstance(presses, int)
    down = series(term, target.page_down, presses, until_still=False)
    return {"up": up, "down": down, "reached_top": presses < plan.max_pages}


def stream(term: Pty, target: Target, plan: Plan, log: Path) -> Json:
    term.type(target.send.format(text="Write the long answer now.").removesuffix("\r"))
    ui = ui_pid(term.pid, target.ui_comm)
    seen = log.stat().st_size if log.exists() else 0
    sent = time.perf_counter()
    os.write(term.fd, b"\r")
    while (not log.exists() or log.stat().st_size == seen) and time.perf_counter() < sent + 60:
        term.pump(0.005)
    asked = time.perf_counter()
    if asked >= sent + 60:
        return {"error": "the model was not asked within 60 s of Enter"}
    pids = term.family()
    cpu0, ui0, bytes0 = cpu_s(pids), cpu_s([ui]), term.total
    end = asked + plan.stream_s + 1.0
    while time.perf_counter() < end and term.pump(0.01) != -1:
        pass
    wall = time.perf_counter() - asked
    out: dict[str, Json] = {"request_ms": _round((asked - sent) * 1000), "wall_s": round(wall, 2),
                            "cpu_pct_ui": round((cpu_s([ui]) - ui0) / wall * 100, 1),
                            "cpu_pct_tree": round((cpu_s(term.family()) - cpu0) / wall * 100, 1),
                            "bytes_per_s": int((term.total - bytes0) / wall)}
    term.settle(1.0, 15)
    return out


def opened(target: Target, plan: Plan, home: Path, log: Path) -> dict[str, Json]:
    term = spawn(target, plan, home, target.open_args)
    out: dict[str, Json] = {}
    try:
        ready = term.wait_for(target.ready, 120)
        term.settle(0.3, 30)
        pids = term.family()
        out["open"] = {"ready_ms": _ms(ready), "rss_ui_kb": rss_kb([ui_pid(term.pid, target.ui_comm)]),
                       "rss_tree_kb": rss_kb(pids), "processes": len(pids)}
        out["typing"] = typing(term, plan.type_text)
        out["scroll"] = scroll(term, target, plan) if target.page_up else None
        if target.page_up:
            term.settle(0.5, 10)
            out["rss_after_scroll"] = {"ui_kb": rss_kb([ui_pid(term.pid, target.ui_comm)]),
                                       "tree_kb": rss_kb(term.family())}
        out["resize_ms"] = [_round(term.resize(c, r)) for c, r in ((80, 30), (160, 50), (COLS, ROWS))]
        out["search_ms"] = _slow(term, target.search, target.search_close, text=plan.word) if target.search else None
        if target.switch and plan.other:
            there = _slow(term, target.switch, "", other=plan.other)
            back = _slow(term, target.switch, "", other=plan.session or "")
            out["switch_ms"] = [there, back]
            out["rss_after_switch_ui_kb"] = rss_kb([ui_pid(term.pid, target.ui_comm)])
        else:
            out["switch_ms"] = None
        out["sessions"] = _list(term, target)
        out["stream"] = stream(term, target, plan, log)
        out["hwm_tree_kb"] = _hwm(term.family())
    finally:
        term.close(target.quit, _dump(plan, "open"))
    return out


def _slow(term: Pty, template: str, close: str, **fill: str) -> Json:
    """An action that ends in Enter: the text typed first, the Enter timed to 250 ms of quiet."""
    keys = template.format(**fill)
    term.type(keys.removesuffix("\r"))
    ms, _ = term.press("\r" if keys.endswith("\r") else "", quiet=0.25, first=10, limit=60)
    if close:
        term.type(close)
    return _round(ms)


def _list(term: Pty, target: Target) -> Json:
    if target.sessions is None:
        return None
    keys = target.sessions
    if keys.endswith("\r") and len(keys) > 1:
        term.type(keys.removesuffix("\r"))
        keys = "\r"
    ms, size = term.press(keys, quiet=0.25, first=10, limit=60)
    if target.sessions_close:
        term.type(target.sessions_close)
    return {"ms": _round(ms), "bytes": size}


def _dump(plan: Plan, phase: str) -> Path | None:
    """Where all a phase wrote is kept (`--dump`), to look at what was measured."""
    if plan.dump is None:
        return None
    plan.dump.mkdir(parents=True, exist_ok=True)
    return plan.dump / f"{time.strftime('%H%M%S')}-{phase}.out"


def _hwm(pids: list[int]) -> int:
    total = 0
    for pid in pids:
        try:
            with open(f"/proc/{pid}/status") as f:
                total += next((int(line.split()[1]) for line in f if line.startswith("VmHWM")), 0)
        except OSError:
            pass
    return total


def _ms(seconds: float | None) -> Json:
    return None if seconds is None else round(seconds * 1000, 1)


def _round(value: float | None) -> Json:
    return None if value is None else round(value, 1)


def warm(name: str, plan: Plan) -> Path:
    """The target's own template: its base copy after one untimed bare launch, so what a UI writes on
    its first start in a home (main seeds skills, SOUL.md, ...) is there before any timed run, as in a
    home in use. What only lives while a UI runs (pid, socket and lock files, logs) is removed."""
    target = TARGETS[name]
    base = plan.main_template if target.main else plan.template
    assert base is not None
    out = plan.work / f"template-{name}"
    shutil.copytree(base, out, symlinks=True)
    write_config(out, 9)
    term = spawn(target, plan, out, ())
    try:
        term.wait_for(target.ready, 120)
        term.settle(1.0, 30)
    finally:
        term.close(target.quit)
    conn = sqlite3.connect(out / "state.db")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    # main's first start provisions its default plugins into <home>/cache/uv (gigabytes, failed offline anyway);
    # no timed run reads it, and every run would copy it.
    shutil.rmtree(out / "cache" / "uv", ignore_errors=True)
    for path in sorted(out.rglob("*"), reverse=True):
        transient = path.suffix in (".pid", ".sock", ".lock") or path.name in ("state.db-wal", "state.db-shm")
        if path.is_symlink() or not (path.is_file() or path.is_dir()) or (path.is_file() and transient):
            path.unlink(missing_ok=True)
    for name_ in ("logs", "runtime"):
        if (out / name_).is_dir():
            _remove(out / name_)
    # main's gateway leaves files that name its socket by a hash of the home's path; a copy elsewhere
    # would point at a socket that is not its own (`invalid_control_pointer`).
    for path in out.glob("gateway*"):
        if path.is_dir() and not path.is_symlink():
            _remove(path)
        else:
            path.unlink(missing_ok=True)
    (out / "spawn-ledger.json").unlink(missing_ok=True)
    return out


def measure(name: str, plan: Plan, tmpl: Path) -> dict[str, Json]:
    target = TARGETS[name]
    fake = provider()
    chars = int(plan.stream_s * plan.tokens_per_s * CHARS_PER_TOKEN)
    delay = CHUNK_CHARS / (plan.tokens_per_s * CHARS_PER_TOKEN)
    log = Path(tempfile.mkdtemp(prefix="log-", dir=plan.work)) / "requests.jsonl"
    server = fake.serve([{"text": reply_text(chars), "chunk_delay": delay}] * 4, log)
    try:
        port = server.server_address[1]
        out: dict[str, Json] = {"target": name}
        with run_home(tmpl, plan.work, port) as home:
            out["launch"] = launch(target, plan, home)
        with run_home(tmpl, plan.work, port) as home:
            if plan.session is None:
                out["sessions"] = _bare_list(target, plan, home)
            else:
                out |= opened(target, plan, home, log)
    finally:
        server.shutdown()
        server.server_close()
    reasons = dict(target.unsupported)
    if plan.session is None:
        reasons["session actions"] = "no --session given: launch and the session list only"
    if plan.other is None:
        reasons["switch"] = "no --other session"
    out["null"] = dict(reasons)
    return out


def _bare_list(target: Target, plan: Plan, home: Path) -> Json:
    term = spawn(target, plan, home, ())
    try:
        term.wait_for(target.ready, 60)
        term.settle(0.3, 10)
        return _list(term, target)
    finally:
        term.close(target.quit, _dump(plan, "list"))


# --- summary -----------------------------------------------------------------------------------------

def leaves(value: Json, path: str = "") -> Iterator[tuple[str, float]]:
    match value:
        case bool() | None | str():
            return
        case int() | float():
            yield path, float(value)
        case list():
            for i, item in enumerate(value):
                yield from leaves(item, f"{path}[{i}]")
        case dict():
            for key, item in value.items():
                if key not in ("target", "run", "null"):
                    yield from leaves(item, f"{path}.{key}" if path else key)


def summary(runs: list[dict[str, Json]]) -> dict[str, Json]:
    out: dict[str, Json] = {}
    for name in dict.fromkeys(str(r["target"]) for r in runs):
        numbers: dict[str, list[float]] = {}
        for run in (r for r in runs if r["target"] == name):
            for path, number in leaves(run):
                numbers.setdefault(path, []).append(number)
        out[name] = {path: [_round(statistics.median(v)), _round(min(v)), _round(max(v))]
                     for path, v in numbers.items()}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--target", action="append", required=True, choices=sorted(TARGETS))
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--session", help="largest, median, or a session id (default: launch and list only)")
    parser.add_argument("--other", default="second", help="the session to switch to: second (largest), or an id")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--work", type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument("--hermes", default=str(REPO / ".venv" / "bin" / "hermes"))
    parser.add_argument("--max-pages", type=int, default=400)
    parser.add_argument("--stream-s", type=float, default=10.0)
    parser.add_argument("--tokens-per-s", type=float, default=80.0)
    parser.add_argument("--dump", type=Path, help="keep each phase's raw output here (it holds session text)")
    parser.add_argument("--b-sh", default="/home/dev/workspaces/_refs/b.sh", help="runs a command in main's env")
    parser.add_argument("--main-hermes", default="/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/"
                        "environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes", help="main's `hermes`")
    parser.add_argument("--main-tui-dir", default="/home/dev/workspaces/_refs/tmp/terminal-v1/bench/main-copy/ui-tui",
                        help="main's ui-tui with dist/entry.js built (HERMES_TUI_DIR)")
    parser.add_argument("--type-text", default="measure how long each key takes to show up here",
                        help="typed into the composer key by key, then erased")
    args = parser.parse_args(argv)
    install = MainInstall(args.b_sh, args.main_hermes, args.main_tui_dir)
    if "main-tui" in args.target and not (Path(args.main_tui_dir) / "dist" / "entry.js").is_file():
        parser.error(f"main-tui needs {args.main_tui_dir}/dist/entry.js: build main's ui-tui in a copy")
    work = Path(tempfile.mkdtemp(prefix="terminal-bench-", dir=args.work))
    try:
        main_tmpl = template_main(args.home, work, install) if any(TARGETS[t].main for t in args.target) else None
        tmpl = template(args.home, work)
        session = pick(tmpl / "state.db", args.session) if args.session else None
        other = pick(tmpl / "state.db", args.other) if session else None
        plan = Plan(args.hermes, tmpl, install, main_tmpl, args.type_text, work, session,
                    other if other != session else None,
                    search_word(tmpl / "state.db", session) if session else "", args.max_pages, args.stream_s,
                    args.tokens_per_s, args.dump)
        templates = {name: warm(name, plan) for name in dict.fromkeys(args.target)}
        load = [round(x, 2) for x in os.getloadavg()]
        runs: list[dict[str, Json]] = []
        for n in range(args.runs):
            for name in args.target:
                run = {"run": n + 1, **measure(name, plan, templates[name])}
                runs.append(run)
                print(json.dumps(run), flush=True)
        print(json.dumps({"summary": summary(runs), "runs": args.runs, "load_before": load,
                          "load_after": [round(x, 2) for x in os.getloadavg()]}), flush=True)
    finally:
        _remove(work)
    return 0


def _remove(path: Path) -> None:
    """One directory at a time (this host does not like large deletions at once)."""
    for child in sorted(path.iterdir()):
        if child.is_dir() and not child.is_symlink():
            _remove(child)
        else:
            child.unlink(missing_ok=True)
    path.rmdir()


if __name__ == "__main__":
    sys.exit(main())
