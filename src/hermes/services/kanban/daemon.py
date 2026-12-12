"""Compatibility entry point for standalone dispatcher installations."""

import os
import signal
import sqlite3
import sys
import threading
import time
from contextlib import closing, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.store import Unreadable
from hermes.gateway import KANBAN_WORKER
from hermes.kanban.runner import Runner
from hermes.services.kanban.verbs import _fmt_ts
from hermes.store import StoreError
from hermes.store.kanban import open_board

if TYPE_CHECKING:
    from hermes.services.kanban import Invocation

_DEPRECATED = """hermes kanban daemon: DEPRECATED — the dispatcher now runs
inside the gateway. To use kanban:

    hermes gateway start       # starts the gateway + embedded dispatcher

Ready tasks will be picked up on the next dispatcher tick
(default: every 60 seconds). Configure via config.yaml:

    kanban:
      dispatch_in_gateway: true      # default
      dispatch_interval_seconds: 60
      failure_limit: 2              # consecutive non-success attempts before auto-block

Running both the gateway AND this standalone daemon will
race for claims. If you truly need the old standalone
daemon (no gateway available), rerun with --force."""

_ERRORS = (OSError, sqlite3.Error, StoreError, Unreadable, ValueError)


def _tick(ctx: Invocation, runner: Runner) -> None:
    args = ctx.args
    result = runner.once(runner.config(), args.board, maximum=args.max, limit=args.failure_limit)
    now = int(time.time())
    if message := runner.warning([result], now):
        print(f"[{_fmt_ts(now)}] WARN {message}", file=sys.stderr, flush=True)
    if args.verbose and (
        result.reclaimed or result.crashed or result.timed_out or result.stale or result.promoted
        or result.spawned or result.auto_blocked
    ):
        print(
            f"[{_fmt_ts(now)}] reclaimed={result.reclaimed} crashed={len(result.crashed)} "
            f"timed_out={len(result.timed_out)} stale={len(result.stale)} promoted={result.promoted} "
            f"spawned={len(result.spawned)} auto_blocked={len(result.auto_blocked)}",
            flush=True,
        )


def command(ctx: Invocation) -> int:
    args = ctx.args
    if not args.force:
        print(_DEPRECATED, file=sys.stderr)
        return 2
    runner = Runner(ctx.home, ctx.environ, worker=KANBAN_WORKER)
    try:
        with runner.boards.lock():
            slug = runner.boards.resolve(args.board)
            with closing(open_board(runner.boards.database(slug, explicit=args.board is not None))):
                pass
    except _ERRORS as error:
        print(f"kanban: {error}", file=sys.stderr)
        return 1
    stop = threading.Event()
    handlers = {}
    pid = str(os.getpid())
    pidfile = Path(args.pidfile) if args.pidfile else None
    try:
        if threading.current_thread() is threading.main_thread():
            for signum in (signal.SIGINT, signal.SIGTERM):
                handlers[signum] = signal.signal(signum, lambda *_: stop.set())
        if pidfile:
            try:
                pidfile.parent.mkdir(exist_ok=True, parents=True)
                pidfile.write_text(pid, encoding="utf-8")
            except OSError as error:
                print(f"warning: could not write pidfile {pidfile}: {error}", file=sys.stderr)
                pidfile = None
        print(
            f"Kanban dispatcher running STANDALONE via --force (interval={args.interval}s, pid={pid}). "
            "Ctrl-C to stop. NOTE: if a gateway is also running with dispatch_in_gateway=true (default), "
            "you have two dispatchers racing for claims.",
            file=sys.stderr, flush=True,
        )
        while not stop.is_set():
            try:
                _tick(ctx, runner)
            except _ERRORS as error:
                print(f"kanban: {error}", file=sys.stderr)
            stop.wait(max(0.1, args.interval))
    finally:
        if pidfile:
            with suppress(OSError):
                if pidfile.read_text(encoding="utf-8") == pid:
                    pidfile.unlink()
        for signum, previous in handlers.items():
            signal.signal(signum, previous)
    print("(dispatcher stopped)")
    return 0
