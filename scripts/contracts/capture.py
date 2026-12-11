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
  turns    scripted conversations against a fake provider (tests/e2e/fake_provider.py):
           the exact chat requests the agent sends (system prompt, tools, messages) and
           what it prints. Within one conversation every request must extend the previous
           one byte for byte, which is the prompt-cache rule.
  db       schema of every SQLite database a home ends up with after a conversation.
  home     names of the files and directories a home ends up with after a conversation.
"""

import argparse
import concurrent.futures
import difflib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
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

# Scripted conversations: the prompt and the steps the fake provider replies with.
TURN_CASES: dict[str, tuple[str, list[dict]]] = {
    "text": ("Say hi.", [{"text": "Hi there."}]),
    "terminal": ("Run echo.", [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}}]},
        {"text": "The tool printed hello-from-tool."}]),
    "files": ("Write, read and patch a note.", [
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "note.txt", "content": "alpha\nbeta\ngamma\n"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "note.txt"}}]},
        {"tool_calls": [{"name": "patch", "arguments": {"path": "note.txt", "old_string": "beta", "new_string": "BETA"}}]},
        {"tool_calls": [{"name": "search_files", "arguments": {"pattern": "BETA", "path": "."}}]},
        {"text": "Patched."}]),
    "parallel": ("Do two things at once.", [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "printf one"}},
                        {"name": "terminal", "arguments": {"command": "printf two; exit 3"}}]},
        {"text": "Both ran."}]),
    "bad-calls": ("Call things wrongly.", [
        {"tool_calls": [{"name": "no_such_tool", "arguments": {"x": 1}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "missing.txt"}}]},
        {"tool_calls": [{"name": "terminal", "arguments": {}}]},
        {"text": "Recovered."}]),
    "skills": ("List skills.", [
        {"tool_calls": [{"name": "skills_list", "arguments": {}}]},
        {"tool_calls": [{"name": "skill_view", "arguments": {"name": "systematic-debugging"}}]},
        {"text": "Listed."}]),
}

USAGE_GROUP = re.compile(r"\{([A-Za-z0-9_,\-]+)\}\s+\.\.\.")  # subparsers render as `{a,b} ...`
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
    usage = " ".join(help_text.split("\n\n", 1)[0].split())
    declared = [name for group in USAGE_GROUP.findall(usage) for name in group.split(",")]
    if "<command> ..." not in usage:  # option choices like `--sort {a,b}` are not commands
        names = [name for name in names if name in declared] or declared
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
                usage = " ".join(proc.stdout.split("\n\n", 1)[0].split())
                if path and not usage.startswith(f"usage: hermes {' '.join(path)}"):
                    continue  # not a command: argparse answered with a parent's help
                seen[path] = hermes.normalize(text)
                if proc.returncode == 0 and len(path) < 6:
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
    skip = {"installs", "cache", "logs", "state", "runtime", "backups", "source-checks"}  # per-machine, unbounded or live
    live = (".sock", ".pid", ".lock", ".heartbeat", "-wal", "-shm", "_heartbeat", "_last_success")
    names = []
    for path in sorted(hermes.home.rglob("*")):
        rel = path.relative_to(hermes.home)
        if rel.parts[0] in skip and len(rel.parts) > 1:
            continue
        if rel.parts[0] == "skills" and len(rel.parts) > 2:
            continue  # bundled skill contents are captured by skills-list
        if path.name.endswith(live):
            continue
        names.append(f"{rel}{'/' if path.is_dir() else ''}")
    (out / "layout.txt").write_text("\n".join(names) + "\n")


def fake_provider():
    spec = importlib.util.spec_from_file_location("fake_provider", REPO / "tests" / "e2e" / "fake_provider.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DATE_LINE = re.compile(r"Conversation started: .*")
DURATION = re.compile(r'("(?:duration|elapsed|duration_ms|elapsed_ms|took)[a-z_]*": )[0-9.]+')


def run_turn(prefix: str, name: str, prompt: str, steps: list[dict], home: Path) -> tuple[str, list[dict]]:
    """Run one scripted conversation; return what hermes printed and the chat requests it sent."""
    work = home.parent / "work"
    work.mkdir(parents=True, exist_ok=True)
    log = home.parent / "requests.jsonl"
    log.unlink(missing_ok=True)
    server = fake_provider().serve(steps, log)
    try:
        port = server.server_address[1]
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        hermes = Hermes(prefix, home)
        proc = subprocess.run(hermes.prefix + ["-z", prompt], env=dict(hermes.env, BENCH_CWD=str(work)), cwd=work,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    finally:
        server.shutdown()
        server.server_close()

    def clean(text: str) -> str:
        text = text.replace(str(work), "$WORK").replace(f"127.0.0.1:{port}", "127.0.0.1:$PORT")
        text = hermes.normalize(text).replace(str(Path.home()), "$USERHOME")
        return DURATION.sub(r"\g<1>0", DATE_LINE.sub("Conversation started: $DATE", text))

    def clean_tree(node):
        """Normalize every string in a request body. Strings are cleaned one at a time so a
        line-oriented pattern can never run across a JSON boundary."""
        if isinstance(node, str):
            return clean(node).removesuffix("\n") if not node.endswith("\n") else clean(node)
        if isinstance(node, list):
            return [clean_tree(item) for item in node]
        if isinstance(node, dict):
            return {key: clean_tree(value) for key, value in node.items()}
        return node

    requests = []
    # Not splitlines(): a reply may hold U+0085 or U+2028, which are text here, not record ends.
    for line in filter(None, log.read_text().split("\n")) if log.exists() else []:
        record = json.loads(line)
        if record["path"].rstrip("/").endswith("/chat/completions") and record["body"].get("tools"):
            requests.append(clean_tree(record["body"]))
    return f"$ hermes -z {prompt!r}\n[exit {proc.returncode}]\n{clean(proc.stdout)}", requests


def prefix_violations(requests: list[dict]) -> list[str]:
    """Where a request fails to extend the one before it: the prompt-cache rule."""
    problems = []
    for n, (before, after) in enumerate(zip(requests, requests[1:], strict=False), start=2):
        if after["tools"] != before["tools"]:
            problems.append(f"request {n}: tools changed mid-conversation")
        if after["messages"][:len(before["messages"])] != before["messages"]:
            problems.append(f"request {n}: earlier messages were rewritten")
    return problems


def capture_turns(prefix: str, out: Path, tmp: Path, jobs: int) -> None:
    out.mkdir(parents=True, exist_ok=True)

    def one(item: tuple[str, tuple[str, list[dict]]]) -> None:
        name, (prompt, steps) = item
        stdout, requests = run_turn(prefix, name, prompt, steps, tmp / f"turn-{name}" / "home")
        case = out / name
        case.mkdir(exist_ok=True)
        (case / "stdout.txt").write_text(stdout)
        if requests:
            first = requests[0]
            (case / "system-prompt.txt").write_text(str(first["messages"][0].get("content", "")) + "\n")
            (case / "tools.json").write_text(json.dumps(first["tools"], indent=1, ensure_ascii=False) + "\n")
            (case / "params.json").write_text(json.dumps(
                {k: v for k, v in first.items() if k not in ("messages", "tools")}, indent=1) + "\n")
            (case / "final-messages.json").write_text(
                json.dumps(requests[-1]["messages"][1:], indent=1, ensure_ascii=False) + "\n")
        (case / "prefix.txt").write_text(
            f"requests: {len(requests)}\n" + "".join(f"VIOLATION {p}\n" for p in prefix_violations(requests)))

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        list(pool.map(one, TURN_CASES.items()))


def stop_daemons(run: Path) -> None:
    """Terminate processes whose HERMES_HOME is inside this capture's run directory.

    A conversation leaves an idle gateway daemon running for its home. Left alone it would
    outlive the temporary home. Reads /proc, so it is a no-op where /proc does not exist.
    """
    def holders() -> list[int]:
        found = []
        for environ in Path("/proc").glob("[0-9]*/environ"):
            try:
                variables = environ.read_bytes().split(b"\0")
            except OSError:
                continue
            if any(v.startswith(b"HERMES_HOME=" + str(run).encode()) for v in variables):
                found.append(int(environ.parent.name))
        return found

    for pid in holders():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + 15  # a daemon still shutting down would recreate the directory
    while holders() and time.monotonic() < deadline:
        time.sleep(0.2)


SECTIONS = ("cli", "outputs", "turns", "db", "home")


def capture(prefix: str, out: Path, only: set[str], jobs: int) -> None:
    # Help text embeds the home path and argparse wraps by column, so the path must have the
    # same length on every run and every machine: a fixed root plus a fixed-width random name.
    # The root is outside the user's home so the product never abbreviates it to `~`.
    root = Path(os.environ.get("CONTRACT_TMP", "/tmp/hermes-contract"))
    root.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="h", dir=root))
    home = run / "home"
    home.mkdir()
    try:
        hermes = Hermes(prefix, home)
        for args in WARM_CASES:
            hermes.run(shlex.split(args))
        if "cli" in only:
            crawl_cli(hermes, out / "cli", jobs)
        if "outputs" in only:
            capture_outputs(hermes, out / "outputs")
        if "turns" in only:
            capture_turns(prefix, out / "turns", run, jobs)
        if only & {"db", "home"}:  # databases and most directories appear only after a conversation
            run_turn(prefix, "warm", *TURN_CASES["terminal"], home)
            for args in WARM_CASES:
                hermes.run(shlex.split(args))
            # The background gateway a conversation starts creates kanban.db late in its boot,
            # so whether the snapshot saw it depended on machine load. Create it on purpose,
            # then stop the gateway so nothing writes while the snapshot is taken.
            hermes.run(["kanban", "list"])
            stop_daemons(run)
        if "db" in only:
            capture_db(hermes, out / "db")
        if "home" in only:
            capture_home(hermes, out / "home")
    finally:
        stop_daemons(run)
        shutil.rmtree(run, ignore_errors=True)


def compare(golden: Path, actual: Path, only: set[str]) -> int:
    failures = 0
    total = 0
    for section in sorted(only):
        want = {p.relative_to(golden / section): p for p in (golden / section).rglob("*") if p.is_file()}
        # A deliberate difference from main lives in intended/<same path>, with its reason in
        # intended/REASONS.md; the golden files themselves stay what main does.
        intended = {p.relative_to(golden / "intended" / section): p
                    for p in (golden / "intended" / section).rglob("*") if p.is_file()}
        # `intended/<path>.absent` says the rewrite does not produce <path> on purpose (its row in
        # REASONS.md says why): the golden file stays, and the check wants the file not to be there.
        absent = {rel.with_name(rel.name.removesuffix(".absent")) for rel in intended if rel.suffix == ".absent"}
        intended = {rel: p for rel, p in intended.items() if rel.suffix != ".absent"}
        want.update(intended)
        for rel in absent:
            want.pop(rel, None)
        got = {p.relative_to(actual / section): p for p in (actual / section).rglob("*") if p.is_file()}
        for rel, path in got.items():
            if rel.name == "prefix.txt" and "VIOLATION" in path.read_text():
                print(f"PROMPT-CACHE VIOLATION  {section}/{rel}\n    {path.read_text().strip()}")
                failures += 1
        total += len(want.keys() | got.keys() | absent)
        for rel in sorted(want.keys() | got.keys() | absent):
            if rel in absent:
                if rel not in got:
                    continue
                print(f"PRODUCED {section}/{rel} (intended absent)")
            elif rel not in got:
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
        note = f", {len(intended)} compared to an intended difference" if intended else ""
        note += f", {len(absent)} absent on purpose" if absent else ""
        print(f"{section}: {len(want)} golden files, {len(got)} captured{note}")
    print(f"MATCH: {total - min(failures, total)} of {total} contract files")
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
