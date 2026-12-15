"""Run the Python test suite as N parallel pytest processes and print one summary.

    python3 scripts/test/shards.py --wrapper /path/to/env-wrapper.sh --main /path/to/main-checkout \
        [--jobs 8] [--homes DIR] [--timings PREVIOUS_RUN] [paths...]

With --timings, distribute the slowest files first using a previous run's JUnit reports.
Otherwise deal files round-robin by size. Each shard is its own pytest process
with its own HERMES_HOME (BENCH_HOME for the wrapper), so shards share nothing but the machine. The
summary lists every FAILED and ERROR line, the totals, and why tests were skipped; logs stay in
--homes for reading.

--main is the original's checkout (with `b.sh` and `baseline.env` beside it, as
scripts/audit/main-setup.sh leaves them, and `bridge/`, the real install of it the upgrade-bridge tests
update: `scripts/compat/bridge_fixture.py`). About 1,300 tests compare against the original and skip
silently without it, so a run without --main says so loudly.
Exit status is 0 only when every shard passed.
"""

import argparse
import re
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def cases(report: Path, files: set[Path]) -> list[tuple[Path | None, ET.Element]]:
    """Resolve pytest's module or module.Class against the files sent to this worker."""
    modules = {".".join(path.relative_to(ROOT).with_suffix("").parts): path for path in files}
    rows = []
    for case in ET.parse(report).iter("testcase"):
        module = case.get("classname", "")
        while module and module not in modules:
            module = module.rpartition(".")[0]
        rows.append((modules.get(module), case))
    return rows


def durations(files: set[Path], previous: Path) -> dict[Path, float]:
    elapsed: dict[Path, float] = defaultdict(float)
    for report in sorted(previous.glob("shard-*.xml")):
        try:
            rows = cases(report, files)
        except ET.ParseError:  # a shard that died writing its report (disk full): its files take the median
            print(f"timings: skipping unreadable {report}", file=sys.stderr)
            continue
        for path, case in rows:
            if path is not None:
                elapsed[path] += float(case.get("time", "0"))
    return dict(elapsed)


def distribute(files: set[Path], jobs: int, times: dict[Path, float]) -> list[list[Path]]:
    """Place each whole file on the worker with the least estimated time left."""
    if not times:
        ordered = sorted(files, key=lambda f: (-f.stat().st_size, f))
        return [ordered[i::jobs] for i in range(jobs)]
    default = statistics.median(times.values())
    shards: list[list[Path]] = [[] for _ in range(jobs)]
    loads = [0.0] * jobs
    for path in sorted(files, key=lambda f: (-times.get(f, default), f)):
        worker = min(range(jobs), key=lambda i: (loads[i], len(shards[i])))
        shards[worker].append(path)
        loads[worker] += times.get(path, default)
    return shards


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--wrapper", required=True, help="script that sets the environment and execs its arguments")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--homes", type=Path, help="fresh results directory (default: a new temporary directory)")
    parser.add_argument("--timings", type=Path, help="previous run directory containing shard-*.xml")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--main", type=Path,
                        help="the original's checkout; sets HERMES_MAIN, HERMES_BASELINE and HERMES_MAIN_BSH/_BIN")
    parser.add_argument("paths", nargs="*", default=["tests", "plugins"])
    args = parser.parse_args()

    if args.jobs < 1:
        parser.error("--jobs must be positive")
    files: set[Path] = set()
    for selection in args.paths:
        path = (ROOT / selection).resolve()
        if not path.is_relative_to(ROOT) or not path.exists():
            parser.error(f"test path missing or outside the checkout: {selection}")
        if path.is_dir():
            files.update(f for f in path.rglob("test_*.py") if f.is_file())
        elif path.is_file() and path.suffix == ".py":
            files.add(path)
        else:
            parser.error(f"expected a Python test file or directory: {selection}")
    if not files:
        parser.error("no test files selected")
    times = durations(files, args.timings) if args.timings else {}
    if args.timings and not times:
        parser.error("no matching test times in the supplied directory")
    shards = distribute(files, args.jobs, times)
    if args.homes is None:
        args.homes = Path(tempfile.mkdtemp(prefix="hermes-test-shards-"))
    args.homes = args.homes.resolve()
    args.homes.mkdir(parents=True, exist_ok=True)
    if any(p.name.startswith(("shard-", "home-")) for p in args.homes.iterdir()):
        parser.error("use a fresh --homes directory for each run")
    # The commit under test and one JUnit file per shard: the parity ledger reads which tests passed from them.
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    try:
        with (args.homes / "RUN").open("x", encoding="utf-8") as stamp:
            stamp.write(f"{head.stdout.strip()}\n")
    except FileExistsError:
        parser.error("use a fresh --homes directory for each run")
    print(f"results: {args.homes}", flush=True)
    main_env: list[str] = []
    if args.main:
        site = next(part for line in (args.main.parent / "baseline.env").read_text().splitlines()
                    if line.startswith("PYTHONPATH=") for part in line.split("=", 1)[1].split(":")
                    if part.endswith("site-packages"))
        python = Path(site).parents[2] / "bin" / "python"
        bsh = args.main.parent / "b.sh"
        main_env = [f"HERMES_MAIN={args.main}", f"HERMES_BASELINE={bsh} {python}",
                    f"HERMES_MAIN_BSH={bsh}", f"HERMES_MAIN_BIN={python.parent / 'hermes'}"]
    started = time.monotonic()
    running = []
    for index, shard in enumerate(shards):
        if not shard:
            continue
        log = (args.homes / f"shard-{index}.log").open("w")
        env_home = args.homes / f"home-{index}"
        command = ["env", f"BENCH_HOME={env_home}", *main_env, args.wrapper, str(ROOT / ".venv/bin/python"),
                   # A file that fails to import is an error, and the shard's other files still run.
                   "-m", "pytest", "-rfEs", "-p", "no:randomly", "--continue-on-collection-errors",
                   f"--junitxml={args.homes / f'shard-{index}.xml'}", *[str(f.relative_to(ROOT)) for f in shard]]
        running.append((index, log, subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)))
    totals: dict[str, int] = {}
    skips: dict[str, int] = {}
    bad: list[str] = []
    executed = 0
    ok = True
    for index, log, process in running:
        try:
            code = process.wait(timeout=max(1, args.timeout - (time.monotonic() - started)))
        except subprocess.TimeoutExpired:
            process.kill()
            code = -9
            bad.append(f"TIMEOUT shard {index}")
        log.close()
        text = (args.homes / f"shard-{index}.log").read_text(errors="replace")
        bad += [line[:200] for line in text.splitlines() if line.startswith(("FAILED ", "ERROR "))]
        for count, reason in re.findall(r"^SKIPPED \[(\d+)\] [^:]+:\d+: (.*)$", text, re.M):
            skips[reason[:80]] = skips.get(reason[:80], 0) + int(count)
        summary = [line for line in text.splitlines() if re.search(r"\d+ (passed|failed|error)", line)]
        last = summary[-1] if summary else ""
        for count, word in re.findall(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)", last):
            totals[word] = totals.get(word, 0) + int(count)
        if code != 0:
            ok = False
            if not summary:
                bad.append(f"NO SUMMARY shard {index} (exit {code}): see {args.homes}/shard-{index}.log")
        else:
            try:
                rows = cases(args.homes / f"shard-{index}.xml", set(shards[index]))
                if not rows:
                    raise ValueError("empty report")
                for path, case in rows:
                    if case.find("failure") is not None or case.find("error") is not None:
                        raise ValueError(f"failed case despite zero exit: {case.get('name')}")
                    if case.find("skipped") is None:
                        if path is None:
                            raise ValueError(f"unselected test module: {case.get('classname')}")
                        executed += 1
            except (OSError, ET.ParseError, ValueError) as error:
                ok = False
                bad.append(f"NO RESULTS shard {index}: {error}")
    if ok and not executed:
        ok = False
        bad.append("NO RESULTS: every selected test was skipped")
    for line in sorted(set(bad)):
        print(line)
    for reason, count in sorted(skips.items(), key=lambda item: -item[1])[:8]:
        print(f"skipped {count:5d}  {reason}")
    if not args.main:
        print("WARNING: no --main: every comparison against the original was skipped")
    print(", ".join(f"{count} {word}" for word, count in sorted(totals.items())),
          f"in {time.monotonic() - started:.0f}s over {len(running)} shards")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
