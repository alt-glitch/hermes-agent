"""`hermes kanban dispatch` (one pass on the current board) and `hermes kanban daemon` (deprecated: the
dispatcher runs in the gateway; `--force` keeps the standalone loop for a host with no gateway), with `main`'s
words (`hermes_cli/kanban_ops.py` `_cmd_dispatch`, `_cmd_daemon`)."""

import json
import logging
import os
import signal
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Final

from hermes.core.estop import Estop, Gate
from hermes.core.home import Home
from hermes.core.json import JsonObject
from hermes.core.units import seconds
from hermes.services.kanban import settings
from hermes.services.kanban._boards import BoardError, slug_of
from hermes.services.kanban._read import Request
from hermes.services.kanban.dispatcher import TickResult, claimer
from hermes.services.kanban.host import Pass, one_pass, plan_of, serve
from hermes.services.kanban.show import stamp
from hermes.services.kanban.verbs import Flags, _err

DEPRECATED: Final = (
    "hermes kanban daemon: DEPRECATED — the dispatcher now runs\ninside the gateway. To use kanban:\n\n"
    "    hermes gateway start       # starts the gateway + embedded dispatcher\n\nReady tasks will be picked up "
    "on the next dispatcher tick\n(default: every 60 seconds). Configure via config.yaml:\n\n    kanban:\n"
    "      dispatch_in_gateway: true      # default\n      dispatch_interval_seconds: 60\n      failure_limit: 2"
    "              # consecutive non-success attempts before auto-block\n\nRunning both the gateway AND this "
    "standalone daemon will\nrace for claims. If you truly need the old standalone\ndaemon (no gateway "
    "available), rerun with --force."
)
log = logging.getLogger("hermes.kanban.dispatcher")


def _plan(request: Request, flags: Flags):
    plan = plan_of(
        settings.effective(request.home, request.environ),
        settings.user(request.home, request.environ),
        spawns=flags.number("max"),
    )
    limit = flags.number("failure_limit")
    return replace(plan, failure_limit=limit) if limit is not None else plan


def _home(request: Request) -> Home:
    return Home.at(request.home)


def _json(result: TickResult, skipped_locked: bool) -> JsonObject:
    return {
        "reclaimed": len(result.reclaimed),
        "crashed": list(result.crashed),
        "timed_out": [],
        "stale": list(result.orphaned),
        "auto_blocked": [],
        "promoted": result.promoted,
        "reaped_terminal_workers": [],
        "spawned": [{"task_id": t, "assignee": who, "workspace": w.workspace or None} for t, who, w in result.spawned],
        "skipped_unassigned": list(result.skipped_unassigned),
        "skipped_nonspawnable": list(result.skipped_nonspawnable),
        "skipped_per_profile_capped": [],
        "auto_assigned_default": [],
        "respawn_guarded": [],
        "rate_limited": [],
        "skipped_locked": skipped_locked,
        "memory_pressure": None,
    }


def _lines(result: TickResult, *, dry: bool, skipped_locked: bool) -> list[str]:
    out = [f"Reclaimed:    {len(result.reclaimed)}"]
    for label, items in (
        ("Crashed:     ", result.crashed),
        ("Timed out:   ", []),
        ("Stale:       ", result.orphaned),
        ("Auto-blocked:", []),
    ):
        out.append(f"{label} {len(items)}")
        if items:
            out.append(f"  {', '.join(items)}")
    out += [f"Promoted:     {result.promoted}", f"Spawned:      {len(result.spawned)}"]
    tag = " (dry)" if dry else ""
    out += [f"  - {t}  ->  {who}  @ {w.workspace or '-'}{tag}" for t, who, w in result.spawned]
    if result.skipped_unassigned:
        out.append(f"Skipped (unassigned): {', '.join(result.skipped_unassigned)}")
    if result.skipped_nonspawnable:
        out.append(f"Skipped (non-spawnable assignee — terminal lane, OK): {', '.join(result.skipped_nonspawnable)}")
    if skipped_locked:
        out.append("Skipped: another dispatcher holds this board's lock (no writes this tick)")
    return out


def dispatch_command(request: Request) -> int:
    """`hermes kanban dispatch`."""
    flags = Flags(request.args)
    try:
        chosen = slug_of(request.board)
    except BoardError as error:
        return _err(f"kanban: {error}")
    slug = request.boards.current(chosen)
    home = _home(request)
    gate = Gate(Estop.of(home), "kanban", log)
    done = one_pass(
        request.root,
        home,
        request.environ,
        _plan(request, flags),
        lock=claimer(),
        pause=gate,
        dry_run=flags.flag("dry_run"),
        only=slug,
    )
    result = done.boards.get(slug, TickResult())
    locked = slug in done.skipped_locked
    if flags.flag("json"):
        print(json.dumps(_json(result, locked), indent=2, ensure_ascii=True))
        return 0
    for line in _lines(result, dry=flags.flag("dry_run"), skipped_locked=locked):
        print(line)
    return 0


def daemon_command(request: Request) -> int:
    """`hermes kanban daemon`."""
    flags = Flags(request.args)
    if not flags.flag("force"):
        return _err(DEPRECATED, 2)
    pidfile = flags.text("pidfile")
    if pidfile:
        try:
            Path(pidfile).parent.mkdir(parents=True, exist_ok=True)
            Path(pidfile).write_text(str(os.getpid()), encoding="utf-8")
        except OSError as error:
            print(f"warning: could not write pidfile {pidfile}: {error}", file=sys.stderr)
    raw_interval = getattr(request.args, "interval", 60.0)
    interval = float(raw_interval) if isinstance(raw_interval, int | float) else 60.0
    print(
        f"Kanban dispatcher running STANDALONE via --force (interval={interval}s, pid={os.getpid()}). Ctrl-C to "
        "stop. NOTE: if a gateway is also running with dispatch_in_gateway=true (default), you have two "
        "dispatchers racing for claims.",
        file=sys.stderr,
    )
    stop, wake = threading.Event(), threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: (stop.set(), wake.set()))
    verbose = flags.flag("verbose")

    def on_pass(done: Pass) -> None:
        if not verbose:
            return
        for result in done.boards.values():
            if result.reclaimed or result.crashed or result.promoted or result.spawned or result.orphaned:
                print(
                    f"[{stamp(int(time.time()))}] reclaimed={len(result.reclaimed)} crashed={len(result.crashed)} "
                    f"timed_out=0 stale={len(result.orphaned)} promoted={result.promoted} "
                    f"spawned={len(result.spawned)} auto_blocked=0",
                    flush=True,
                )

    limit = flags.number("failure_limit")
    try:
        served = serve(
            _home(request),
            request.environ,
            stop,
            wake,
            on_pass=on_pass,
            spawns=flags.number("max"),
            interval=seconds(interval),
            failure_limit=limit,
        )
    finally:
        if pidfile:
            Path(pidfile).unlink(missing_ok=True)
    if not served:
        return _err("kanban daemon: another dispatcher is running for this Hermes root", 1)
    return 0


__all__ = ["DEPRECATED", "daemon_command", "dispatch_command"]
