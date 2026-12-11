"""Run the rewrite against copies of real Hermes homes and report what breaks.

    python3 scripts/compat/homes.py --fixtures DIR --scratch DIR --hermes 'WRAPPER .venv/bin/hermes' \
        [--home NAME ...] [--jobs N] [--keep]

Each directory under --fixtures is a home written by a real install. It is never touched: every
home is copied to --scratch first (`cp -a`), and commands run with HERMES_HOME set to the copy, for
the root profile and for each named profile under `profiles/`.

Two passes per profile. Read pass: commands that must not change the home; afterwards the copy is
compared with the fixture and every created, deleted or modified file is listed. Write pass:
commands allowed to change it (a session rename would go here), run last.

A command passes when it exits with a code in its allowed set, prints no Python traceback and does
not answer "not in this build". The report names failures by command and first error line only; it
contains no file contents. Reports go to --scratch (outside the repository): homes are private.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

READ = [  # (argv, allowed exit codes)
    (["--version"], {0}),
    (["config", "path"], {0}),
    (["config", "show"], {0}),
    (["config", "check"], {0, 1}),
    (["status"], {0}),
    (["doctor"], {0, 1}),
    (["dump"], {0}),
    (["profile", "list"], {0}),
    (["sessions", "list"], {0}),
    (["sessions", "list", "--limit", "5"], {0}),
    (["sessions", "stats"], {0}),
    (["skills", "list"], {0}),
    (["skills", "check"], {0, 1}),
    (["tools", "list"], {0}),
    (["plugins", "list"], {0}),
    (["mcp", "list"], {0}),
    (["auth", "list"], {0}),
    (["auth", "status"], {0, 1}),
    (["cron", "list"], {0}),
    (["cron", "status"], {0, 1}),
    (["kanban", "list"], {0}),
    (["kanban", "stats"], {0}),
    (["gateway", "status"], {0, 1, 3}),
    (["gateway", "list"], {0}),
    (["pairing", "list"], {0}),
    (["webhook", "list"], {0}),
    (["memory", "status"], {0}),
    (["insights"], {0}),
    (["logs", "--lines", "5"], {0}),
]
# Files a read-only command may touch without it counting as a change (caches, logs, locks).
VOLATILE = ("logs/", "cache/", ".lock", "-wal", "-shm", ".pid", "__pycache__")
UNBUILT = ("is not in this build", "not supported by this build")


@dataclass
class Result:
    home: str
    profile: str
    command: str
    exit: int
    seconds: float
    verdict: str        # ok | unbuilt | traceback | exit | timeout
    first_error: str


def snapshot(root: Path) -> dict[str, tuple[int, str]]:
    """Relative path -> (size, content hash for files up to 8 MB, else size and mtime)."""
    out: dict[str, tuple[int, str]] = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        if stat.st_size <= 8 << 20:
            digest = hashlib.blake2b(path.read_bytes(), digest_size=12).hexdigest()
        else:
            digest = f"mtime:{stat.st_mtime_ns}"
        out[path.relative_to(root).as_posix()] = (stat.st_size, digest)
    return out


def changes(before: dict[str, tuple[int, str]], after: dict[str, tuple[int, str]]) -> dict[str, list[str]]:
    quiet = lambda name: any(mark in name for mark in VOLATILE)  # noqa: E731
    return {
        "created": sorted(n for n in after.keys() - before.keys() if not quiet(n)),
        "deleted": sorted(n for n in before.keys() - after.keys() if not quiet(n)),
        "modified": sorted(n for n in before.keys() & after.keys() if before[n] != after[n] and not quiet(n)),
    }


def run(hermes: list[str], home: Path, name: str, profile: str, argv: list[str], allowed: set[int]) -> Result:
    env = {**os.environ, "BENCH_HOME": str(home), "HERMES_HOME": str(home), "NO_COLOR": "1", "COLUMNS": "120"}
    for key in [k for k in env if k.endswith("_API_KEY") or k.endswith("_TOKEN")]:
        env.pop(key)
    command = [*hermes, *(["-p", profile] if profile != "default" else []), *argv]
    start = time.monotonic()
    try:
        done = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace", timeout=120,
                              stdin=subprocess.DEVNULL)
        code, text = done.returncode, done.stdout + "\n" + done.stderr
    except subprocess.TimeoutExpired:
        return Result(name, profile, " ".join(argv), -1, 120.0, "timeout", "")
    seconds = time.monotonic() - start
    lines = [line for line in text.splitlines() if line.strip()]
    if "Traceback (most recent call last)" in text:
        verdict, first = "traceback", (lines[-1] if lines else "")
    elif any(mark in text for mark in UNBUILT):
        verdict, first = "unbuilt", ""
    elif code not in allowed:
        verdict, first = "exit", (lines[-1] if lines else "")
    else:
        verdict, first = "ok", ""
    return Result(name, profile, " ".join(argv), code, round(seconds, 3), verdict, first[:200])


def profiles_of(home: Path) -> list[str]:
    root = home / "profiles"
    if not root.is_dir():
        return ["default"]
    return ["default", *(p.name for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith("."))]


def one_home(fixture: Path, scratch: Path, hermes: list[str], keep: bool) -> dict[str, object]:
    copy = scratch / fixture.name
    if copy.exists():
        shutil.rmtree(copy)
    subprocess.run(["cp", "-a", "--reflink=auto", str(fixture), str(copy)], check=True)
    before = snapshot(copy)
    results = [run(hermes, copy, fixture.name, profile, argv, allowed)
               for profile in profiles_of(copy) for argv, allowed in READ]
    report = {"home": fixture.name, "profiles": profiles_of(copy), "results": [asdict(r) for r in results],
              "changed_by_read_commands": changes(before, snapshot(copy))}
    if not keep:
        shutil.rmtree(copy)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--hermes", required=True)
    parser.add_argument("--home", action="append")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    homes = [p for p in sorted(args.fixtures.iterdir()) if p.is_dir() and (not args.home or p.name in args.home)]
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        reports = list(pool.map(lambda h: one_home(h, args.scratch, shlex.split(args.hermes), args.keep), homes))
    (args.scratch / "report.json").write_text(json.dumps(reports, indent=1))
    total = bad = 0
    for report in reports:
        results = report["results"]
        assert isinstance(results, list)
        counts: dict[str, int] = {}
        for r in results:
            counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        total += len(results)
        bad += len(results) - counts.get("ok", 0)
        changed = report["changed_by_read_commands"]
        assert isinstance(changed, dict)
        verdicts = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
        print(f"{report['home']}: {len(report['profiles'])} profiles, {verdicts}"
              + f"; read commands created {len(changed['created'])}, modified {len(changed['modified'])}, "
              f"deleted {len(changed['deleted'])} files")
    by_command: dict[tuple[str, str, str], int] = {}
    for report in reports:
        for r in report["results"]:  # type: ignore[union-attr]
            if r["verdict"] != "ok":
                key = (r["command"], r["verdict"], r["first_error"] if r["verdict"] != "unbuilt" else "")
                by_command[key] = by_command.get(key, 0) + 1
    for (command, verdict, error), count in sorted(by_command.items(), key=lambda item: (-item[1], item[0])):
        print(f"  {count:3d}x  {verdict:9s} hermes {command}" + (f"   {error}" if error else ""))
    print(f"PASS: {total - bad} of {total}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
