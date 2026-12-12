#!/usr/bin/env python3
"""Time CLI cases on one or more trees, alternating sides so drift favors neither.

    scripts/metrics/bench.py --side base='/path/b.sh /path/venv/bin/hermes' \
                             --side new='/path/n.sh /path/venv/bin/hermes' \
                             --runs 7 [--case 'version=--version'] [--json out.json]

One sample is one process from exec to exit, wall clock. Each sample gets a fresh
HERMES_HOME copy-free: the side's launcher decides the home (BENCH_HOME is exported
per side so sides never share state). A sample counts as an error when the exit code
differs from the case's expected code or stdout is empty. Errors are reported, never
dropped silently. Prints median, min, max per side and the ratio of medians
for successful cases. Writes results before exiting nonzero if a sample failed.
"""

import argparse
import json
import os
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path

CASES: dict[str, tuple[str, int]] = {
    "version": ("--version", 0),
    "help": ("--help", 0),
    "chat-help": ("chat --help", 0),
    "config-path": ("config path", 0),
    "profile-list": ("profile list", 0),
    "sessions-list": ("sessions list", 0),
    "cron-list": ("cron list", 0),
    "skills-list": ("skills list", 0),
    "status": ("status", 0),
    "gateway-status": ("gateway status", 0),
    "pm-status": ("pm status", 0),
    "prompt-size": ("prompt-size", 0),
    "completion": ("completion bash", 0),
}


def sample(prefix: list[str], args: str, home: Path, expect: int) -> tuple[float, bool]:
    env = dict(os.environ, BENCH_HOME=str(home))
    start = time.perf_counter()
    proc = subprocess.run(prefix + shlex.split(args), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=300)
    elapsed = time.perf_counter() - start
    return elapsed, proc.returncode == expect and bool(proc.stdout.strip())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", action="append", required=True, metavar="NAME=CMD")
    ap.add_argument("--case", action="append", metavar="NAME=ARGS")
    ap.add_argument("--only", help="comma-separated built-in case names")
    ap.add_argument("--runs", type=int, default=7)
    ap.add_argument("--homes", default="/home/dev/workspaces/_refs/tmp/bench")
    ap.add_argument("--json")
    ns = ap.parse_args()
    if ns.runs < 1:
        ap.error("--runs must be positive")

    sides = {name: shlex.split(cmd) for name, cmd in (s.split("=", 1) for s in ns.side)}
    cases = dict(CASES)
    if ns.only:
        cases = {k: v for k, v in CASES.items() if k in ns.only.split(",")}
    for extra in ns.case or []:
        name, args = extra.split("=", 1)
        cases[name] = (args, 0)

    homes = {name: Path(ns.homes) / name for name in sides}
    for home in homes.values():
        home.mkdir(parents=True, exist_ok=True)
    print(f"load {os.getloadavg()[0]:.2f} on {os.cpu_count()} cpus, {ns.runs} runs per side, alternating")

    results: dict[str, dict[str, dict[str, float | int]]] = {}
    failed = False
    for case, (args, expect) in cases.items():
        for name, prefix in sides.items():  # one unreported warm-up per side: page cache, pyc
            sample(prefix, args, homes[name], expect)
        times: dict[str, list[float]] = {name: [] for name in sides}
        errors = dict.fromkeys(sides, 0)
        for _ in range(ns.runs):
            for name, prefix in sides.items():
                elapsed, ok = sample(prefix, args, homes[name], expect)
                times[name].append(elapsed)
                errors[name] += not ok
        results[case] = {}
        row = [f"{case:15}"]
        for name in sides:
            med = statistics.median(times[name])
            results[case][name] = {"median_ms": med * 1e3, "min_ms": min(times[name]) * 1e3,
                                   "max_ms": max(times[name]) * 1e3, "errors": errors[name]}
            row.append(f"{name} {med * 1e3:8.1f} ms [{min(times[name]) * 1e3:.1f}..{max(times[name]) * 1e3:.1f}]"
                       f"{' ERRORS=' + str(errors[name]) if errors[name] else ''}")
        names = list(sides)
        if any(errors.values()):
            failed = True
            row.append("comparison unavailable")
        elif len(names) == 2:
            a, b = (results[case][n]["median_ms"] for n in names)
            row.append(f"x{a / b:.1f}")
        print("  ".join(row), flush=True)
    if ns.json:
        report = {"load": os.getloadavg()[0], "runs": ns.runs, "results": results}
        Path(ns.json).write_text(json.dumps(report, indent=1))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
