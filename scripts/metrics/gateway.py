#!/usr/bin/env python3
"""Time `hermes gateway run` from exec to its ready line, on two trees, alternating.

    scripts/metrics/gateway.py --side main='/path/b.sh /path/venv/bin/hermes' \
                               --side new='/path/n.sh /path/venv/bin/hermes' --runs 7 [--warm]

Ready is the line `Press Ctrl+C to stop` in `<home>/logs/gateway.log` (both trees log it when the
gateway serves). No platform is configured. Each sample gets a fresh home (`BENCH_HOME`) and a
private lock directory; with `--warm` the home is booted once untimed first, so the sample sees
what a restart sees. After ready the gateway gets SIGINT and must exit. Prints the load average
before and after, then median, min, max per side.
"""
from __future__ import annotations

import argparse
import os
import shlex
import shutil
import signal
import statistics
import subprocess
import time
from pathlib import Path

READY = "Press Ctrl+C to stop"


def boot(prefix: list[str], home: Path, timeout: float = 120) -> float:
    env = dict(os.environ, BENCH_HOME=str(home), HERMES_HOME=str(home),
               HERMES_GATEWAY_LOCK_DIR=str(home / "locks"), XDG_STATE_HOME=str(home / "xdg-state"))
    log = home / "logs" / "gateway.log"
    seen = log.read_text(errors="replace").count(READY) if log.exists() else 0
    start = time.perf_counter()
    proc = subprocess.Popen([*prefix, "gateway", "run"], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        while True:
            if log.exists() and log.read_text(errors="replace").count(READY) > seen:
                elapsed = time.perf_counter() - start
                break
            if proc.poll() is not None:
                raise RuntimeError(f"exited {proc.returncode} before ready")
            if time.perf_counter() - start > timeout:
                raise RuntimeError("no ready line")
            time.sleep(0.005)
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    return elapsed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", action="append", required=True, metavar="NAME=CMD")
    ap.add_argument("--runs", type=int, default=7)
    ap.add_argument("--warm", action="store_true")
    ap.add_argument("--homes", default="/home/dev/workspaces/_refs/tmp/gateway/bench")
    ns = ap.parse_args()
    sides = [(name, shlex.split(cmd)) for name, _, cmd in (s.partition("=") for s in ns.side)]
    root = Path(ns.homes)
    results: dict[str, list[float]] = {name: [] for name, _ in sides}
    print(f"load before: {os.getloadavg()}")
    for run in range(ns.runs):
        for name, prefix in sides:
            home = root / f"{name}-{run}"
            shutil.rmtree(home, ignore_errors=True)
            home.mkdir(parents=True)
            if ns.warm:
                boot(prefix, home)
            results[name].append(boot(prefix, home))
            shutil.rmtree(home, ignore_errors=True)
    print(f"load after: {os.getloadavg()}")
    for name, values in results.items():
        print(f"{name}: median {statistics.median(values) * 1000:.0f} ms, range {min(values) * 1000:.0f}-"
              f"{max(values) * 1000:.0f} ms, runs {len(values)}: {[round(v * 1000) for v in values]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
