"""Run the Python test suite as N parallel pytest processes and print one summary.

    python3 scripts/test/shards.py --wrapper /path/to/env-wrapper.sh --main /path/to/main-checkout \
        [--jobs 8] [--homes DIR] [paths...]

Test files are dealt round-robin (largest first) into N shards; each shard is its own pytest process
with its own HERMES_HOME (BENCH_HOME for the wrapper), so shards share nothing but the machine. The
summary lists every FAILED and ERROR line, the totals, and why tests were skipped; logs stay in
--homes for reading.

--main is the original's checkout (with `b.sh` and `baseline.env` beside it). About 1,300 tests
compare against the original and skip silently without it, so a run without --main says so loudly.
Exit status is 0 only when every shard passed.
"""

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--wrapper", required=True, help="script that sets the environment and execs its arguments")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--homes", type=Path, default=Path("/tmp/hermes-test-shards"))
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--main", type=Path, help="the original's checkout; sets HERMES_MAIN and HERMES_BASELINE")
    parser.add_argument("paths", nargs="*", default=["tests", "plugins"])
    args = parser.parse_args()

    found = (f for p in args.paths for f in ([ROOT / p] if (ROOT / p).is_file() else (ROOT / p).rglob("test_*.py")))
    files = sorted(set(found), key=lambda f: -f.stat().st_size)
    shards = [files[i::args.jobs] for i in range(args.jobs)]
    args.homes.mkdir(parents=True, exist_ok=True)
    # The commit under test and one JUnit file per shard: the parity ledger reads which tests passed from them.
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    (args.homes / "RUN").write_text(f"{head.stdout.strip()}\n", encoding="utf-8")
    main_env: list[str] = []
    if args.main:
        site = next(part for line in (args.main.parent / "baseline.env").read_text().splitlines()
                    if line.startswith("PYTHONPATH=") for part in line.split("=", 1)[1].split(":")
                    if part.endswith("site-packages"))
        python = Path(site).parents[2] / "bin" / "python"
        main_env = [f"HERMES_MAIN={args.main}", f"HERMES_BASELINE={args.main.parent / 'b.sh'} {python}"]
    started = time.monotonic()
    running = []
    for index, shard in enumerate(shards):
        if not shard:
            continue
        log = (args.homes / f"shard-{index}.log").open("w")
        env_home = args.homes / f"home-{index}"
        command = ["env", f"BENCH_HOME={env_home}", *main_env, args.wrapper, str(ROOT / ".venv/bin/python"),
                   "-m", "pytest", "-rfEs", "-p", "no:randomly",
                   f"--junitxml={args.homes / f'shard-{index}.xml'}", *[str(f.relative_to(ROOT)) for f in shard]]
        running.append((index, log, subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)))
    totals: dict[str, int] = {}
    skips: dict[str, int] = {}
    bad: list[str] = []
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
