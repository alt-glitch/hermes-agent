#!/usr/bin/env python3
"""Time the session store's hot verbs on one or more trees over the same seeded file.

    scripts/metrics/bench_store.py seed --side base='<launcher> <python>' --out DIR [--sessions 2000 --messages 50]
    scripts/metrics/bench_store.py run --side base='<launcher> <python>' --side new='<launcher> <python>' \
                                       --seeded DIR [--runs 5] [--json out.json]

``seed`` writes one store of N sessions by M messages through the side's public store API
(``sessions.create`` and ``messages.append_batch``), deterministic for a given N and M, into
``DIR/home/state.db``. ``run`` copies that home once per side, opens each copy once untimed (a
newer tree migrates it there), then runs the sides alternately, ``--runs`` processes each. One
process times, after ``import persistence_assembly``:

    open      open_persistence(scope, eager=True) on the existing file
    list20    sessions.list_sessions(LAST_ACTIVE, limit 20, compact rows)
    load      messages.read_conversation(one 50-message session)
    fts_rare  search.search_messages(a word in one message)
    fts_common search.search_messages(a word in about a third of the messages)
    append    messages.append(one row) to an existing session

``open`` is one cold call; every other case is the median of 5 calls after one warm call. The
report is the median and range of those per-process numbers over the runs. A side is a launcher
command that sets the tree's environment and cwd and honors BENCH_HOME (the rewrite's
``wt/<id>.sh`` and the baseline's ``b.sh``), followed by that tree's python.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

WORDS = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa "
         "quebec romeo sierra tango uniform victor whiskey xray yankee zulu database migration kubernetes "
         "python rewrite").split()
RARE = "zanzibarquux"
COMMON = "kubernetes"
CASES = ("import", "open", "list20", "load", "fts_rare", "fts_common", "append")


def _child_seed(home: Path, n_sessions: int, n_messages: int) -> None:
    import random

    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import NewSession
    from persistence_assembly import open_persistence, profile_scope

    rng = random.Random(1)

    def text(n: int) -> str:
        return " ".join(rng.choice(WORDS) for _ in range(n))

    db = open_persistence(profile_scope(home=home), eager=True)
    base = 1_780_000_000.0
    for s in range(n_sessions):
        sid = f"20261201_{s:06d}_{s * 7919 % 1_000_000:06x}"
        db.sessions.create(NewSession(session_id=sid, source="cli", model="m", cwd="/tmp/w"))
        rows = []
        for i in range(n_messages):
            ts = base + s * 60 + i
            if i % 3 == 2:
                rows.append(NewMessage(role="tool", content=text(60), tool_call_id=f"c{i}", tool_name="terminal",
                                       timestamp=ts))
            elif i % 3 == 1:
                rows.append(NewMessage(role="assistant", content=text(40), timestamp=ts))
            else:
                extra = f" {RARE}" if s == n_sessions // 3 and i == 3 else ""
                rows.append(NewMessage(role="user", content=text(15) + extra, timestamp=ts))
        db.messages.append_batch(sid, rows)
    db.close()


def _median_ms(fn, repeats: int = 5) -> float:
    fn()
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return statistics.median(samples)


def _child_run(home: Path) -> dict[str, float]:
    t0 = time.perf_counter()
    import persistence_assembly
    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import SessionOrder, SessionQuery, SessionWindow

    out = {"import": (time.perf_counter() - t0) * 1000}
    t0 = time.perf_counter()
    db = persistence_assembly.open_persistence(persistence_assembly.profile_scope(home=home), eager=True)
    out["open"] = (time.perf_counter() - t0) * 1000
    listed = db.sessions.list_sessions(SessionQuery(order=SessionOrder.LAST_ACTIVE), SessionWindow(limit=20),
                                       compact_rows=True)
    assert len(listed) == 20, len(listed)
    sid = "20261201_001000_" + f"{1000 * 7919 % 1_000_000:06x}"
    assert len(db.messages.read_conversation(sid)) >= 50
    assert len(db.search.search_messages(RARE, limit=20)) == 1
    out["list20"] = _median_ms(lambda: db.sessions.list_sessions(
        SessionQuery(order=SessionOrder.LAST_ACTIVE), SessionWindow(limit=20), compact_rows=True))
    out["load"] = _median_ms(lambda: db.messages.read_conversation(sid))
    out["fts_rare"] = _median_ms(lambda: db.search.search_messages(RARE, limit=20))
    out["fts_common"] = _median_ms(lambda: db.search.search_messages(COMMON, limit=20))
    tail = "20261201_000500_" + f"{500 * 7919 % 1_000_000:06x}"
    out["append"] = _median_ms(lambda: db.messages.append(tail, NewMessage(role="user", content="bench append")))
    db.close()
    return out


def _side(spec: str) -> tuple[str, list[str]]:
    name, _, command = spec.partition("=")
    return name, shlex.split(command)


def _spawn(command: list[str], home: Path, *args: str) -> str:
    env = dict(os.environ, BENCH_HOME=str(home))
    proc = subprocess.run([*command, str(Path(__file__).resolve()), *args], env=env, capture_output=True, text=True)
    if proc.returncode:
        raise SystemExit(f"{' '.join(command)} {' '.join(args)} failed:\n{proc.stderr[-4000:]}")
    return proc.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--side", required=True)
    seed.add_argument("--out", required=True, type=Path)
    seed.add_argument("--sessions", type=int, default=2000)
    seed.add_argument("--messages", type=int, default=50)
    run = sub.add_parser("run")
    run.add_argument("--side", action="append", required=True)
    run.add_argument("--seeded", required=True, type=Path)
    run.add_argument("--runs", type=int, default=5)
    run.add_argument("--json", type=Path)
    child = sub.add_parser("child")
    child.add_argument("mode", choices=("seed", "run"))
    child.add_argument("args", nargs="*")
    ns = parser.parse_args()

    if ns.cmd == "child":
        sys.path.insert(0, os.getcwd())
        home = Path(os.environ["HERMES_HOME"])
        if ns.mode == "seed":
            _child_seed(home, int(ns.args[0]), int(ns.args[1]))
        else:
            print(json.dumps(_child_run(home)))
        return

    if ns.cmd == "seed":
        _, command = _side(ns.side)
        home = ns.out / "home"
        home.mkdir(parents=True, exist_ok=True)
        t0 = time.perf_counter()
        _spawn(command, home, "child", "seed", str(ns.sessions), str(ns.messages))
        size = (home / "state.db").stat().st_size
        print(f"seeded {ns.sessions}x{ns.messages} in {time.perf_counter() - t0:.1f}s, state.db {size / 1e6:.1f} MB")
        return

    sides = [_side(spec) for spec in ns.side]
    homes = {}
    for name, command in sides:
        home = ns.seeded / f"run-{name}"
        if home.exists():
            shutil.rmtree(home)
        shutil.copytree(ns.seeded / "home", home)
        _spawn(command, home, "child", "run")  # untimed: a newer tree migrates the copy here
        homes[name] = home
    samples: dict[str, list[dict[str, float]]] = {name: [] for name, _ in sides}
    for _ in range(ns.runs):
        for name, command in sides:
            samples[name].append(json.loads(_spawn(command, homes[name], "child", "run").strip().splitlines()[-1]))
    report = {}
    print(f"{'case':<11}" + "".join(f"{name + ' median [min..max] ms':>34}" for name, _ in sides))
    for case in CASES:
        row = f"{case:<11}"
        for name, _ in sides:
            values = [s[case] for s in samples[name]]
            med = statistics.median(values)
            report.setdefault(name, {})[case] = {"median": med, "min": min(values), "max": max(values),
                                                  "runs": values}
            row += f"{med:>14.2f} [{min(values):8.2f}..{max(values):8.2f}]"
        print(row)
    if ns.json:
        ns.json.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
