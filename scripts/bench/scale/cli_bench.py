"""`hermes sessions ...` on a scale fixture, the rewrite against `main`: wall time, peak memory, SQL.

    .venv/bin/python scripts/bench/scale/cli_bench.py <home> <out.json> [--main <main's hermes>] [--runs 3]

Each command runs `--runs` times (the first after the others' runs, so the file is in the page cache like a
second use), median wall time and the largest peak RSS kept; one more run is traced (`sqltrace`) for its
statement count, time and full scans. Commands only read (list, stats, pinned): the fixture is unchanged.
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import sqltrace  # noqa: E402

COMMANDS = (
    ("sessions list", ["sessions", "list"]),
    ("sessions list --limit 500", ["sessions", "list", "--limit", "500"]),
    ("sessions list --all --limit 2000", ["sessions", "list", "--all", "--limit", "2000"]),
    ("sessions list --workspace repo3", ["sessions", "list", "--workspace", "repo3"]),
    ("sessions pinned", ["sessions", "pinned"]),
    ("sessions stats", ["sessions", "stats"]),
)
MAIN_ENV = Path("/home/dev/workspaces/_refs/baseline.env")


def environment(home: Path, main: bool, trace: Path | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "__HERMES", "PYTHON"))}
    if main:
        for line in MAIN_ENV.read_text().splitlines():
            key, _, value = line.partition("=")
            if key and not key.startswith("#"):
                env[key] = value
    env["HERMES_HOME"] = str(home)
    env["TZ"] = "UTC"
    env["COLUMNS"] = "160"
    if trace is not None:
        env["HERMES_SQLTRACE"] = str(trace)
        env["PYTHONPATH"] = ":".join(p for p in (str(HERE / "hook"), env.get("PYTHONPATH", "")) if p)
    return env


def once(argv: list[str], env: dict[str, str], cwd: str) -> tuple[float, float, int]:
    start = time.perf_counter()
    proc = subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    _, status, usage = os.wait4(proc.pid, 0)
    took = (time.perf_counter() - start) * 1000
    proc.returncode = os.waitstatus_to_exitcode(status)
    return took, usage.ru_maxrss / 1024, proc.returncode


def bench(home: Path, hermes: str, main: bool, runs: int, scratch: Path) -> list[dict]:
    cwd = "/home/dev/workspaces/_refs/hermes-baseline" if main else str(REPO)
    out = []
    for name, args in COMMANDS:
        times, peaks, codes = [], [], set()
        for _ in range(runs):
            took, peak, code = once([hermes, *args], environment(home, main, None), cwd)
            times.append(took)
            peaks.append(peak)
            codes.add(code)
        trace = Path(tempfile.mkdtemp(prefix="cli-", dir=scratch))
        once([hermes, *args], environment(home, main, trace), cwd)
        events = [e for f in trace.glob("*.jsonl") for e in sqltrace.load(f)]
        summary = sqltrace.summarise([e for e in events if e["db"] == "state.db"], home / "state.db")
        out.append({"action": name, "ms": round(statistics.median(times), 1), "peak_mb": round(max(peaks), 1),
                    "exit": sorted(codes), **summary})
        print(f"{'main' if main else 'new '} {out[-1]['ms']:>8.1f} ms {out[-1]['peak_mb']:>6.1f} MB "
              f"{summary['queries']:>5} q {summary['sql_ms']:>8.1f} ms sql  {name}"
              f"{'  FULL SCAN' if summary['full_scans'] else ''}  exit {sorted(codes)}", flush=True)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("home", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--new", default=str(REPO / ".venv" / "bin" / "hermes"),
                        help="the rewrite's hermes (default: this tree's)")
    parser.add_argument("--main", help="main's hermes executable (compares when given)")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    scratch = Path(tempfile.mkdtemp(prefix="cli-bench-", dir=args.out.parent))
    report = {"surface": "cli", "home": str(args.home),
              "new": bench(args.home, args.new, False, args.runs, scratch)}
    if args.main:
        report["main"] = bench(args.home, args.main, True, args.runs, scratch)
    args.out.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
