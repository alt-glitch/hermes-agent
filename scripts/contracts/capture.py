#!/usr/bin/env python3
"""Capture what a user can observe from a hermes install, as text files that diff cleanly.

    scripts/contracts/capture.py capture --hermes 'CMD PREFIX' --out DIR
    scripts/contracts/capture.py check   --hermes 'CMD PREFIX' [--golden contracts] [--only cli,db]

The harness is black-box on purpose: it only runs the `hermes` command and reads the files
it leaves behind, so the same script judges the original code and any rewrite of it. The
committed `contracts/` directory was captured from the original code (commit 770108ef16);
`check` re-captures from the tree under test and fails on any difference.

Sections:
  cli      `--help` text of every command, found by crawling subcommands from the root.
  outputs  stdout of deterministic read-only commands on a fresh home.
  db       schema of every SQLite database a fresh home ends up with.
  home     names of the files and directories a fresh home ends up with.
"""

import argparse
import concurrent.futures
import difflib
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WIDTH = "100"

# Read-only commands whose stdout is a pure function of a fresh home.
OUTPUT_CASES = {
    "config-path": "config path",
    "config-env-path": "config env-path",
    "config-show": "config show",
    "config-check": "config check",
    "profile-list": "profile list",
    "sessions-list": "sessions list",
    "cron-list": "cron list",
    "skills-list": "skills list",
    "completion-bash": "completion bash",
    "completion-zsh": "completion zsh",
    "completion-fish": "completion fish",
    "pm-help": "pm --help",
}
# Commands that make a fresh home create everything it creates lazily.
WARM_CASES = ("--version", "sessions list", "cron list", "skills list", "profile list", "config show")

USAGE_GROUP = re.compile(r"\{([A-Za-z0-9_,\-]+)\}")
LISTED_COMMAND = re.compile(r"^ {4}([a-z][a-z0-9_\-]*)(?: \(([^)]*)\))?(?:\s{2,}|\s*$)")
VERSION = re.compile(r"v?git\.[0-9a-f]{7,}|\b[0-9a-f]{8}\b(?= *$)|\(\d{4}\.\d+\.\d+\)")


class Hermes:
    def __init__(self, prefix: str, home: Path) -> None:
        self.prefix = shlex.split(prefix)
        self.home = home
        self.env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), COLUMNS=WIDTH,
                        LINES="50", NO_COLOR="1", TERM="dumb", LC_ALL="C.UTF-8", TZ="UTC",
                        HERMES_NO_UPDATE_CHECK="1")
        self.env.pop("FORCE_COLOR", None)

    def run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(self.prefix + args, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=180)

    def normalize(self, text: str) -> str:
        text = text.replace(str(self.home), "$HERMES_HOME")
        install = self.install_root()
        if install:
            text = text.replace(install, "$INSTALL")
        text = VERSION.sub("$VERSION", text)
        return "\n".join(line.rstrip() for line in text.splitlines()) + "\n"

    _install: str | None = None

    def install_root(self) -> str:
        if self._install is None:
            match = re.search(r"Install directory: (.+)", self.run(["--version"]).stdout)
            self._install = match.group(1).strip() if match else ""
        return self._install


def subcommands(help_text: str) -> list[str]:
    """Names of the subcommands a help page offers. Aliases in parentheses are skipped."""
    names: list[str] = []
    in_positional = False
    for line in help_text.splitlines():
        if line.rstrip().endswith(":") and not line.startswith(" "):
            in_positional = line.startswith("positional arguments")
            continue
        if in_positional and (match := LISTED_COMMAND.match(line)):
            names.append(match.group(1))
    if not names:  # a parser with no per-command help lists its choices only in the usage line
        usage = help_text.split("\n\n", 1)[0]
        for group in USAGE_GROUP.findall(usage):
            names.extend(group.split(","))
    return list(dict.fromkeys(names))


def crawl_cli(hermes: Hermes, out: Path, jobs: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    seen: dict[tuple[str, ...], str] = {}
    frontier: list[tuple[str, ...]] = [()]
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        while frontier:
            results = list(pool.map(lambda path: hermes.run([*path, "--help"]), frontier))
            next_frontier: list[tuple[str, ...]] = []
            for path, proc in zip(frontier, results, strict=True):
                text = proc.stdout if proc.returncode == 0 else f"[exit {proc.returncode}]\n{proc.stdout}{proc.stderr}"
                seen[path] = hermes.normalize(text)
                if proc.returncode == 0 and len(path) < 5:
                    for name in subcommands(proc.stdout):
                        child = (*path, name)
                        if child not in seen:
                            next_frontier.append(child)
            frontier = list(dict.fromkeys(next_frontier))
    for path, text in seen.items():
        (out / ("hermes" + "".join(f" {p}" for p in path) + ".txt").replace(" ", "__")).write_text(text)
    index = "".join(f"hermes {' '.join(path)}".rstrip() + "\n" for path in sorted(seen))
    (out / "INDEX").write_text(index)


def capture_outputs(hermes: Hermes, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, args in OUTPUT_CASES.items():
        proc = hermes.run(shlex.split(args))
        body = hermes.normalize(proc.stdout)
        (out / f"{name}.txt").write_text(f"$ hermes {args}\n[exit {proc.returncode}]\n{body}")


def capture_db(hermes: Hermes, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for db in sorted(hermes.home.rglob("*.db")):
        if "installs" in db.relative_to(hermes.home).parts:
            continue
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master "
                               "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
            version = con.execute("PRAGMA user_version").fetchone()[0]
            journal = con.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            con.close()
        lines = [f"-- {db.relative_to(hermes.home)}", f"-- user_version={version} journal_mode={journal}"]
        lines += [f"-- {kind} {name} on {table}\n{sql or '(auto)'};" for kind, name, table, sql in rows]
        (out / (str(db.relative_to(hermes.home)).replace("/", "__") + ".sql")).write_text("\n".join(lines) + "\n")


def capture_home(hermes: Hermes, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    skip = {"installs", "cache", "logs"}  # machine-specific or unbounded
    names = []
    for path in sorted(hermes.home.rglob("*")):
        rel = path.relative_to(hermes.home)
        if rel.parts[0] in skip and len(rel.parts) > 1:
            continue
        if rel.parts[0] == "skills" and len(rel.parts) > 2:
            continue  # bundled skill contents are captured by skills-list
        if path.suffix in {".db-wal", ".db-shm", ".lock"} or path.name.endswith(("-wal", "-shm")):
            continue
        names.append(f"{rel}{'/' if path.is_dir() else ''}")
    (out / "layout.txt").write_text("\n".join(names) + "\n")


SECTIONS = ("cli", "outputs", "db", "home")


def capture(prefix: str, out: Path, only: set[str], jobs: int) -> None:
    home = Path(tempfile.mkdtemp(prefix="contract-home-", dir=os.environ.get("CONTRACT_TMP")))
    try:
        hermes = Hermes(prefix, home)
        for args in WARM_CASES:
            hermes.run(shlex.split(args))
        if "cli" in only:
            crawl_cli(hermes, out / "cli", jobs)
        if "outputs" in only:
            capture_outputs(hermes, out / "outputs")
        if "db" in only:
            capture_db(hermes, out / "db")
        if "home" in only:
            capture_home(hermes, out / "home")
    finally:
        shutil.rmtree(home, ignore_errors=True)


def compare(golden: Path, actual: Path, only: set[str]) -> int:
    failures = 0
    for section in sorted(only):
        want = {p.relative_to(golden / section): p for p in (golden / section).rglob("*") if p.is_file()}
        got = {p.relative_to(actual / section): p for p in (actual / section).rglob("*") if p.is_file()}
        for rel in sorted(want.keys() | got.keys()):
            if rel not in got:
                print(f"MISSING  {section}/{rel}")
            elif rel not in want:
                print(f"EXTRA    {section}/{rel}")
            elif want[rel].read_text() != got[rel].read_text():
                print(f"DIFFERS  {section}/{rel}")
                diff = difflib.unified_diff(want[rel].read_text().splitlines(), got[rel].read_text().splitlines(),
                                            "golden", "actual", lineterm="", n=1)
                for line in list(diff)[:14]:
                    print(f"    {line}")
            else:
                continue
            failures += 1
        print(f"{section}: {len(want)} golden files, {len(got)} captured")
    return failures


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=("capture", "check"))
    ap.add_argument("--hermes", required=True, help="command prefix that runs hermes, as one string")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--golden", type=Path, default=REPO / "contracts")
    ap.add_argument("--only", default=",".join(SECTIONS))
    ap.add_argument("--jobs", type=int, default=12)
    ns = ap.parse_args()
    only = set(ns.only.split(","))
    if ns.mode == "capture":
        if ns.out is None:
            ap.error("capture needs --out")
        capture(ns.hermes, ns.out, only, ns.jobs)
        return 0
    with tempfile.TemporaryDirectory(prefix="contract-check-") as tmp:
        capture(ns.hermes, Path(tmp), only, ns.jobs)
        failures = compare(ns.golden, Path(tmp), only)
    print("PASS" if not failures else f"FAIL: {failures} contract files differ")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
