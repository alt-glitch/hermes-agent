"""Run the rewrite against copies of real Hermes homes and report what breaks.

    python3 scripts/compat/homes.py --fixtures DIR --scratch DIR --hermes 'WRAPPER .venv/bin/hermes' \
        [--main 'WRAPPER main/hermes'] [--offline] [--battery read,config,turn] \
        [--home NAME ...] [--profile NAME ...] [--only CMD ...] [--jobs N] [--keep]

Each directory under --fixtures is a home written by a real install. It is never touched: every
home is copied to --scratch first (`cp -a`), and commands run with HERMES_HOME set to the copy, for
the root profile and for each named profile under `profiles/` (an empty profile directory and the
dot-directories `main` skips included as `main` lists them: dot-directories are not profiles).

Batteries:
  read    display commands; afterwards the copy is compared with the fixture and every created,
          deleted or modified file is listed (none may change unless `main` intends it).
  profiles  bare `profile`, `profile show` of each named profile, then `profile use` each with
          `config path` and `profile` after it (the sticky choice), and back to default.
  config  every `config.yaml*` generation in the profile (the `.bak` copies are a corpus of old
          config versions) is put in place in turn and `config check` / `config show` run on it.
  sessions  stored history in use, per profile with sessions: `sessions export` of the most recent
          session, `chat -Q --resume` of it and `--continue` (the prompt rebuilt from what `main` stored),
          the model's `session_search` over the existing index, and a resumed long session compacted.
  turn    a one-shot turn against tests/e2e/fake_provider.py with the profile's model pointed at
          it (by the hermes under test's own `config set`), so the prompt assembly meets the home's
          memories, skills and SOUL files; each side runs in a network namespace with only loopback,
          where the fake provider listens. The first request body is kept and, with --main,
          compared with the one `main` sent. With --keep-plugin-provider, a profile whose model.provider
          is a plugin provider with a stand-in (`PLUGIN_CLIS`) keeps it: the stand-in program answers
          instead of the fake provider, so the turn goes through the plugin (its port on this build).

A command passes when it exits with a code in its allowed set, prints no Python traceback and does
not answer "not in this build". With --main, `main` runs the same command on its own copy and the
two outputs are compared after normalizing what must differ (paths, versions, times): the report
says same or different and keeps each difference under --scratch/diff. Reports go to --scratch
(outside the repository): homes are private, so the printed summary names commands and first error
lines only.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import difflib
import hashlib
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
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
    (["auth", "status"], {2}),  # main: a usage error, the provider is required
    (["cron", "list"], {0}),
    (["cron", "status"], {0, 1}),
    (["kanban", "list"], {0}),
    (["kanban", "stats"], {0}),
    (["gateway", "status"], {0, 1, 3}),
    (["gateway", "list"], {0}),
    (["pairing", "list"], {0}),
    (["webhook", "list"], {0, 1}),  # main: 1 when the webhook platform is off
    (["memory", "status"], {0}),
    (["insights"], {0}),
    (["insights", "--days", "7"], {0}),
    (["insights", "--source", "cli"], {0}),
    (["insights", "--days", "365", "--source", "telegram"], {0}),
    (["logs", "--lines", "5"], {0, 1}),  # main: 1 when the profile has no agent.log yet
]
CONFIG = [(["config", "check"], {0, 1}), (["config", "show"], {0}), (["dump"], {0})]
# Files a read-only command may touch without it counting as a change (caches, logs, locks).
VOLATILE = ("logs/", "cache/", ".lock", "-wal", "-shm", ".pid", "__pycache__")
UNBUILT = ("is not in this build", "not supported by this build")
OFFLINE = ["unshare", "-rn", "--map-current-user"]
FAKE_PROVIDER = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "fake_provider.py"
FAKE_PORT = 18431  # the fake provider's port inside each side's own network namespace (a stored session names it)
# Plugin providers that drive a program, the variable that names it, and the stand-in for it.
PLUGIN_CLIS = {"claude-subscription-directsdk-experimental": (
    "CLAUDE_SUBSCRIPTION_DIRECTSDK_COMMAND", Path(__file__).resolve().parents[2] / "tests" / "e2e" / "fake_claude.py")}


@dataclass
class Result:
    home: str
    profile: str
    command: str
    exit: int
    seconds: float
    verdict: str        # ok | unbuilt | traceback | exit | timeout
    first_error: str
    main_exit: int | None = None
    same: bool | None = None     # with --main: normalized output and exit code equal


@dataclass
class Side:
    """One copy of a home and the hermes that runs on it."""
    name: str           # new | main
    hermes: list[str]
    home: Path
    offline: bool
    cwd: Path
    outputs: dict[str, tuple[int, str]] = field(default_factory=dict)

    def run(self, profile: str, argv: list[str], extra_env: dict[str, str] | None = None,
            timeout: int = 120, prefix: list[str] | None = None) -> tuple[int, str, float]:
        env = {**os.environ, "BENCH_HOME": str(self.home), "HERMES_HOME": str(self.home), "NO_COLOR": "1",
               "COLUMNS": "120", "BENCH_CWD": str(self.cwd), "TZ": "UTC", "HERMES_NO_UPDATE_CHECK": "1",
               **(extra_env or {})}
        for key in [k for k in env if k.endswith("_API_KEY") or k.endswith("_TOKEN")]:
            env.pop(key)
        where = prefix if prefix is not None else (OFFLINE if self.offline else [])
        command = [*where, *self.hermes, *(["-p", profile] if profile != "default" else []), *argv]
        start = time.monotonic()
        try:
            done = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace",
                                  timeout=timeout, stdin=subprocess.DEVNULL, cwd=self.cwd)
        except subprocess.TimeoutExpired:
            return -1, "<timeout>", float(timeout)
        return done.returncode, done.stdout + "\n" + done.stderr, time.monotonic() - start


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


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_RULES = [
    # Facts of the install, not of the home: they differ by construction.
    (re.compile(r"^Hermes Agent v.*$", re.M), "Hermes Agent <install>"),
    (re.compile(r"^(\s*Install directory:).*$", re.M), r"\1 <install>"),
    (re.compile(r"^(\s*OpenAI SDK:).*$", re.M), r"\1 <sdk>"),
    (re.compile(r"^(version:|openai_sdk:)(\s+).*$", re.M), r"\1\2<install>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?"), "<time>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<date>"),
    (re.compile(r"\b\d{1,2}:\d{2}(:\d{2})?( ?[AP]M)?\b"), "<clock>"),
    (re.compile(r"\b\d+(\.\d+)? ?(ms|s|sec|seconds?|minutes?|mins?|m|hours?|h|days?|d) ago\b"), "<ago>"),
    (re.compile(r"\bjust now\b"), "<ago>"),
    (re.compile(r"\b[vV]?\d+\.\d+\.\d+([.\-+][0-9A-Za-z.]+)?\b"), "<ver>"),
    (re.compile(r"\b(pid|PID)[ =:]*\d+"), "pid <n>"),
    (re.compile(r"\b\d+(\.\d+)?ms\b"), "<ms>"),
    (re.compile(r"\b[0-9a-f]{10,40}\b"), "<hex>"),
]


# Differences with a name, removed before comparing (each is either `main` talking about its own install, or
# a recorded intended difference). Applied to normalized text, so a stored run can be compared again
# (`--recompare`) as rows are added. (name, pattern, replacement)
NAMED: list[tuple[str, re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    # main's own install: a marker its updater left says its running gateways predate its code.
    ("main-stale-update-banner", re.compile(
        r"^⚠ A previous `hermes update` pulled new code but did not restart running gateways\.\n"
        r"(  .*\n){1,3}", re.M), ""),
    # The one line the rewrite prints when it upgrades a file `main` wrote (config.yaml, state.db); `main`
    # does the same upgrade silently (REASONS.md rows "config.yaml from an older main", "state.db from an
    # older main").
    ("upgrade-notice", re.compile(r"^\n?Upgraded (\S*config\.yaml from version |\S+\.db \().*\n?", re.M), ""),
    # A wall-clock age printed in seconds; the two sides read the clock a second apart.
    ("age-seconds", re.compile(r"^(Oldest ready task age: )\d+s$", re.M), r"\1<n>s"),
    # `doctor`'s sections about the install itself (its interpreter, trust store, packages, launcher, tools,
    # Relay runtime): facts of each side's install, not of the home (as tests/differential/test_cli_status_vs_main
    # leaves them out).
    ("doctor-install-sections", re.compile(
        r"^(◆ (?:Python Environment|SSL / CA Certificates|Required Packages|Command Installation|External Tools"
        r"|NeMo Relay Plugins))\n(?:  .*\n)*", re.M), r"\1\n  <install>\n"),
    # Where each side is installed (`config show`'s Install row).
    ("install-path", re.compile(r"^(  Install: +).*$", re.M), r"\1<install>"),
]


def _tied_tools(match: re.Match[str]) -> str:
    """The `insights` Top Tools rows with tools of equal count in name order, and the names of the
    rows tied with the last shown one blanked when some are cut (`... and N more tools`): which tied
    tool `main` lists first, or keeps in the top 15, follows set iteration and changes run to run
    (agent/insights.py `_get_tool_usage`, `set(...) | set(...)` under hash randomization)."""
    rows = [(line, int(line.split()[-2].replace(",", ""))) for line in match.group("rows").splitlines(True)]
    cut = match.group("more") is not None
    out = []
    for count, group in itertools.groupby(rows, key=lambda row: row[1]):
        lines = sorted(line for line, _ in group)
        if cut and count == rows[-1][1]:
            lines = ["  " + "<tied>".ljust(28) + line[2 + max(28, len(line.split()[0])):] for line in lines]
        out += lines
    return match.group("head") + "".join(out) + (match.group("more") or "")


NAMED.append(("main-tool-tie-order", re.compile(
    r"(?P<head>^  🔧 Top Tools\n  ─+\n  Tool .*\n)(?P<rows>(?:  \S+ +[\d,]+ +[\d.]+%\n)+)"
    r"(?P<more>  \.\.\. and \d+ more tools\n)?", re.M), _tied_tools))


def named(text: str) -> tuple[str, list[str]]:
    hits = []
    for name, pattern, repl in NAMED:
        text, n = pattern.subn(repl, text)
        if n:
            hits.append(name)
    return text.rstrip("\n") + "\n", hits  # a removed block may leave the blank lines that led into it


def normalize(text: str, side: Side) -> str:
    text = _ANSI.sub("", text)
    text = text.replace(str(side.home), "$HERMES_HOME").replace(str(side.cwd), "$CWD")
    if side.home.is_relative_to(Path.home()):
        text = text.replace("~/" + side.home.relative_to(Path.home()).as_posix(), "$HERMES_HOME")
    text = text.replace(str(Path.home()), "~")
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"


def verdict_of(code: int, text: str, allowed: set[int]) -> tuple[str, str]:
    lines = [line for line in text.splitlines() if line.strip()]
    if code == -1:
        return "timeout", ""
    if re.search(r"^Traceback \(most recent call last\):$", text, re.M):  # not the words inside stored text
        return "traceback", (lines[-1] if lines else "")
    if any(mark in text for mark in UNBUILT):
        return "unbuilt", next((ln for ln in lines if any(m in ln for m in UNBUILT)), "")
    if code not in allowed:
        return "exit", (lines[-1] if lines else "")
    return "ok", ""


def slug(argv: list[str]) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", "-".join(argv)).strip("_") or "root"


def profiles_of(home: Path) -> list[str]:
    root = home / "profiles"
    if not root.is_dir():
        return ["default"]
    return ["default", *(p.name for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith("."))]


def profile_dir(home: Path, profile: str) -> Path:
    return home if profile == "default" else home / "profiles" / profile


class Battery:
    """Runs commands on the rewrite's copy and, in compare mode, on `main`'s, and records both."""

    def __init__(self, name: str, new: Side, main: Side | None, scratch: Path) -> None:
        self.name, self.new, self.main, self.scratch = name, new, main, scratch
        self.results: list[Result] = []
        self.private: list[str] = profiles_of(new.home)
        self.set_aside_state = False
        self.sessions_limit = 2
        self.keep_plugin_provider = False
        # The config.yaml generations each profile came with, listed before any command runs: a backup an
        # upgrade writes on one side (`config.yaml.bak-<utc>`) is not a generation the other side has.
        self.generations = {profile: sorted(
            p.name for p in profile_dir(new.home, profile).glob("config.yaml*")
            if p.is_file() and not p.name.endswith((".lock", ".tmp")) and p.name != "config.yaml")
            for profile in self.private}

    def compare(self, profile: str, label: list[str], argv: list[str], allowed: set[int],
                env: dict[str, str] | None = None) -> Result:
        sides = [self.new] + ([self.main] if self.main else [])
        with concurrent.futures.ThreadPoolExecutor(len(sides)) as pool:
            runs = list(pool.map(lambda s: s.run(profile, argv, env), sides))
        code, text, seconds = runs[0]
        verdict, first = verdict_of(code, text, allowed)
        for name in {profile, *self.private} - {"default"}:  # profile names are the user's
            first = first.replace(name, "<profile>")
        result = Result(self.name, profile, " ".join(label), code, round(seconds, 3), verdict, first[:200])
        texts = []
        for side, (c, t, _) in zip(sides, runs, strict=True):
            body = f"exit {c}\n" + normalize(t, side)
            texts.append(named(body)[0])
            out = self.scratch / "out" / side.name / self.name / profile / f"{slug(label)}.txt"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(body)
        if self.main:
            result.main_exit = runs[1][0]
            result.same = texts[0] == texts[1]
            if not result.same:
                diff = self.scratch / "diff" / self.name / profile / f"{slug(label)}.diff"
                diff.parent.mkdir(parents=True, exist_ok=True)
                diff.write_text("".join(difflib.unified_diff(
                    texts[1].splitlines(True), texts[0].splitlines(True), "main", "rewrite", n=2)))
        self.results.append(result)
        return result


# What makes a directory under profiles/ a profile for `main` (hermes_constants.py
# `_PROFILE_IDENTITY_MARKERS`): a directory holding none of them is refused by `-p` ("does not exist").
IDENTITY = ("config.yaml", ".env", "SOUL.md", "profile.yaml", "auth.json", "state.db")


def is_shell(home: Path, profile: str) -> bool:
    where = profile_dir(home, profile)
    return profile != "default" and not any((where / m).is_file() or (where / m).is_symlink() for m in IDENTITY)


def battery_read(b: Battery, profiles: list[str], only: list[str] | None) -> None:
    for profile in profiles:
        shell = is_shell(b.new.home, profile)
        for argv, allowed in READ:
            if only and " ".join(argv) not in only:
                continue
            b.compare(profile, argv, argv, {1} if shell else allowed)


def battery_profiles(b: Battery, profiles: list[str]) -> None:
    """Profile discovery and switching: bare `profile`, `profile show` of each named profile, then the
    write pass: `profile use` each, `config path` and `profile` with no `-p` (the sticky choice
    resolves), and back to default. Labels number the profiles: their names are the user's."""
    b.compare("default", ["profile"], ["profile"], {0})
    named = [p for p in profiles if p != "default"]
    for index, name in enumerate(named):
        allowed = {1} if is_shell(b.new.home, name) else {0}
        b.compare("default", ["profile", "show", f"<p{index}>"], ["profile", "show", name], allowed)
    for index, name in enumerate(named):
        if is_shell(b.new.home, name):
            continue
        b.compare("default", ["profile", "use", f"<p{index}>"], ["profile", "use", name], {0})
        b.compare("default", ["config", "path", f"(after use <p{index}>)"], ["config", "path"], {0})
        b.compare("default", ["profile", f"(after use <p{index}>)"], ["profile"], {0})
    if named:
        b.compare("default", ["profile", "use", "default"], ["profile", "use", "default"], {0})


def battery_config(b: Battery, profiles: list[str]) -> None:
    """Each config.yaml generation is put in place in turn; the current one is restored after. `main`
    upgrades a config once per installed revision, so its record of that is removed first: each
    generation meets `main` as an upgrading user's first start. After the commands the two files
    (as each side left them) are compared as data."""
    sides = [b.new] + ([b.main] if b.main else [])
    for profile in profiles:
        for gen in b.generations.get(profile, []):
            saved = []
            for side in sides:
                where = profile_dir(side.home, profile)
                current = where / "config.yaml"
                backup = where / ".compat-config.yaml.current"
                shutil.copy2(current, backup) if current.exists() else None
                shutil.copy2(where / gen, current)
                saved.append((current, backup))
                if side.name == "main":
                    for record in side.home.glob("installs/*/bootstrap/*.json"):
                        record.unlink()
            try:
                for argv, allowed in CONFIG:
                    b.compare(profile, [*argv, f"<{generation_label(gen)}>"], argv, allowed)
                if b.main:
                    compare_files(b, profile, f"<{generation_label(gen)}>", [c for c, _ in saved])
            finally:
                for current, backup in saved:
                    if backup.exists():
                        shutil.move(backup, current)


def compare_files(b: Battery, profile: str, label: str, files: list[Path]) -> None:
    """The upgraded config.yaml of each side, as data (comments and layout may differ)."""
    import yaml

    trees = []
    for path in files:
        try:
            trees.append(json.dumps(yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}, sort_keys=True,
                                    indent=1, default=str))
        except Exception as error:
            trees.append(f"<unreadable: {type(error).__name__}>")
    same = trees[0] == trees[1]
    result = Result(b.name, profile, f"config.yaml after {label}", 0, 0.0, "ok", "", 0, same)
    if not same:
        diff = b.scratch / "diff" / b.name / profile / f"config-file-{slug([label])}.diff"
        diff.parent.mkdir(parents=True, exist_ok=True)
        diff.write_text("".join(difflib.unified_diff(trees[1].splitlines(True), trees[0].splitlines(True),
                                                     "main", "rewrite", n=2)))
    b.results.append(result)


def generation_label(name: str) -> str:
    """config.yaml.bak-20260605-105256 -> bak-<stamp>; the label keeps no user-chosen suffix text."""
    rest = name.removeprefix("config.yaml").lstrip(".")
    return "bak-" + str(abs(hash(rest)) % 10_000) if rest else "current"


def battery_turn(b: Battery, profiles: list[str]) -> None:
    """One `hermes -z` turn per profile against a fake provider. Each side runs in a network namespace
    of its own with only loopback up: the fake provider listens there, nothing else is reachable."""
    sides = [b.new] + ([b.main] if b.main else [])
    for profile in profiles:
        if is_shell(b.new.home, profile):
            continue
        if b.set_aside_state:  # meet the prompt assembly without the session store (F1: v34 files)
            for side in sides:
                for db in profile_dir(side.home, profile).glob("state.db*"):
                    db.rename(db.with_name("compat-aside-" + db.name))
        run_turn(b, profile, "-z <turn>", ["-z", "Say hello."], [{"text": "Hello from the fake provider."}],
                 keep_plugin=b.keep_plugin_provider)


def run_turn(b: Battery, profile: str, label: str, argv: list[str], script: list[dict],
             sets: list[tuple[str, str]] = (), every: bool = False, keep_plugin: bool = False) -> Result:
    """*argv* on both sides inside their loopback namespaces, the profile's model pointed at a fake provider
    playing *script* (*keep_plugin*: a plugin provider with a stand-in in `PLUGIN_CLIS` is kept, its stand-in
    answers). Compared: the first request that carried tools (every one with *every*) and the exit."""
    sides = [b.new] + ([b.main] if b.main else [])
    name = slug([label])
    logs = [b.scratch / "turn" / side.name / b.name / profile / f"{name}.jsonl" for side in sides]
    for log in logs:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.unlink(missing_ok=True)
    prefix = [*loopback_only(), sys.executable, str(Path(__file__).resolve()), "--turn-inside"]

    def turn(pair: tuple[Side, Path]) -> tuple[int, str, float]:
        # A state dir of its own: main's one-shot starts a gateway, which must not meet the machine's
        # per-user host-gateway record (another Hermes's gateway) or the other side's.
        state = b.scratch / "state" / pair[0].name / b.name
        state.mkdir(parents=True, exist_ok=True)
        env = {"COMPAT_TURN_LOG": str(pair[1]), "XDG_STATE_HOME": str(state), "COMPAT_TURN_ARGV": json.dumps(argv),
               "COMPAT_TURN_SCRIPT": json.dumps(script), "COMPAT_TURN_SETS": json.dumps(list(sets))}
        if keep_plugin:
            env["COMPAT_KEEP_PLUGIN_PROVIDER"] = "1"
        try:
            return pair[0].run(profile, [], env, timeout=600, prefix=prefix)
        finally:
            stop_strays(pair[0].home)

    with concurrent.futures.ThreadPoolExecutor(len(sides)) as pool:
        runs = list(pool.map(turn, zip(sides, logs, strict=True)))
    code, text, seconds = runs[0]
    verdict, first = verdict_of(code, text, {0})
    for private in {profile, *b.private} - {"default"}:
        first = first.replace(private, "<profile>")
    result = Result(b.name, profile, label, code, round(seconds, 3), verdict, first[:200])
    bodies = [turn_bodies(log, side, every) for log, side in zip(logs, sides, strict=True)]
    for side, (c, t, _), body in zip(sides, runs, bodies, strict=True):
        out = b.scratch / "out" / side.name / b.name / profile / f"{name}.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f"exit {c}\n" + normalize(t, side) + "--- requests with tools ---\n" + body)
    if b.main:
        result.main_exit = runs[1][0]
        result.same = bodies[0] == bodies[1] and code == runs[1][0]
        if bodies[0] != bodies[1]:
            diff = b.scratch / "diff" / b.name / profile / f"{name}-request.diff"
            diff.parent.mkdir(parents=True, exist_ok=True)
            diff.write_text("".join(difflib.unified_diff(
                bodies[1].splitlines(True), bodies[0].splitlines(True), "main", "rewrite", n=2)))
    b.results.append(result)
    return result


def session_facts(db: Path) -> dict[str, str]:
    """From a copy's state.db (read only): the most recent of a person's own sessions with messages, the one
    with the most messages, and a search word that occurs in the most recent one's user messages (scratch use only)."""
    import sqlite3
    from collections import Counter

    conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    try:
        # A person's own chats: `main` refuses a message typed into a scheduled job's session (cron) and a
        # subagent's or a kanban worker's session is not one a person resumes.
        rows = conn.execute("SELECT s.id, COUNT(m.id) AS n, MAX(m.timestamp) AS last FROM sessions s "
                            "JOIN messages m ON m.session_id = s.id "
                            "WHERE COALESCE(s.source, '') NOT IN ('cron', 'subagent', 'kanban') "
                            "GROUP BY s.id ORDER BY last DESC").fetchall()
        if not rows:
            return {}
        recent = rows[0][0]
        longest = max(rows, key=lambda r: r[1])[0]
        texts = [t for (t,) in conn.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'user'",
                                             (recent,)) if isinstance(t, str)]
    finally:
        conn.close()
    words = Counter(w.lower() for t in texts for w in re.findall(r"[A-Za-z]{6,}", t))
    return {"recent": recent, "longest": longest, "word": words.most_common(1)[0][0] if words else "hermes"}


def relocate(db: Path, cwd: Path) -> None:
    """Every session's recorded working folder becomes *cwd* and its model the fake provider's (on a scratch
    copy only)."""
    import sqlite3

    runtime = {"provider": "custom", "base_url": f"http://127.0.0.1:{FAKE_PORT}/v1", "api_mode": "chat_completions",
               "model": "fake-model", "fallback_active": False}
    conn = sqlite3.connect(db)
    try:
        conn.execute("UPDATE sessions SET cwd = ? WHERE cwd IS NOT NULL", (str(cwd),))
        for sid, raw in conn.execute("SELECT id, model_config FROM sessions").fetchall():
            try:
                config = json.loads(raw) if raw else {}
            except ValueError:
                config = {}
            config = config if isinstance(config, dict) else {}
            config.update(gateway_runtime=runtime, provider="custom")
            conn.execute("UPDATE sessions SET model = 'fake-model', model_config = ?, billing_provider = 'custom' "
                         "WHERE id = ?", (json.dumps(config), sid))
        # `main` freezes a local session's launch policy (folder, model, the whole config) in state_meta and
        # resumes from it, not from config.yaml.
        rows = conn.execute("SELECT key, value FROM state_meta WHERE key LIKE 'gateway.local_policy.v1:%'").fetchall()
        for key, raw in rows:
            try:
                record = json.loads(raw)
                policy = record["policy"]
            except (ValueError, KeyError, TypeError):
                continue
            policy["cwd"], policy["model"] = str(cwd), "fake-model"
            # The frozen credentials name the home they were bound in: a copy is another home to `main`.
            policy["config_secret_ref"] = policy["credential_ref"] = None
            try:
                terminal = json.loads(policy.get("terminal_json") or "{}")
            except ValueError:
                terminal = None
            if isinstance(terminal, dict):
                for name in [n for n in terminal if n.upper().endswith("CWD")]:
                    terminal[name] = str(cwd)
                policy["terminal_json"] = json.dumps(terminal)
            for field, patch in (("config_json", "model"), ("request_json", None)):
                try:
                    inner = json.loads(policy.get(field) or "{}")
                except ValueError:
                    continue
                if not isinstance(inner, dict):
                    continue
                if patch:
                    inner[patch] = {"provider": "custom", "base_url": runtime["base_url"], "default": "fake-model",
                                    "api_key": "fake-key", "api_mode": "chat_completions"}
                else:
                    inner.update(provider="custom", base_url=runtime["base_url"], model="fake-model", cwd=str(cwd))
                policy[field] = json.dumps(inner)
            conn.execute("UPDATE state_meta SET value = ? WHERE key = ?", (json.dumps(record), key))
        conn.commit()
    finally:
        conn.close()


def battery_sessions(b: Battery, profiles: list[str]) -> None:
    """Stored history written by `main`, used: resume the most recent session and continue it, `--continue`,
    the model's `session_search` over the existing full-text index, `sessions export` of that session, and a
    resumed long session pushed into compaction. Each case on both sides, the requests compared. Each profile's
    config.yaml is put back afterwards (the cases point the model at the fake provider with `config set`)."""
    chosen = [p for p in profiles if not is_shell(b.new.home, p) and (profile_dir(b.new.home, p) / "state.db").exists()]
    chosen.sort(key=lambda p: -(profile_dir(b.new.home, p) / "state.db").stat().st_size)
    for profile in chosen[:b.sessions_limit]:  # the largest histories: each case costs minutes on `main`
        sides = [b.new] + ([b.main] if b.main else [])
        saved = {side.name: (profile_dir(side.home, profile) / "config.yaml").read_bytes() for side in sides
                 if (profile_dir(side.home, profile) / "config.yaml").exists()}
        try:
            sessions_cases(b, profile)
        finally:
            for side in sides:
                if side.name in saved:
                    (profile_dir(side.home, profile) / "config.yaml").write_bytes(saved[side.name])


def sessions_cases(b: Battery, profile: str) -> None:
    db = profile_dir(b.new.home, profile) / "state.db"
    facts = session_facts(db)
    if facts:
        b.compare(profile, ["sessions", "export", "-", "--session-id", "<recent>"],
                  ["sessions", "export", "-", "--session-id", facts["recent"]], {0})
        # As stored: `main` restores the session's own model and provider (cdd0a26031) and refuses a turn
        # whose recorded working folder is gone (2c27f97cb5); real sessions recorded another machine's paths.
        run_turn(b, profile, "chat --resume <recent> (as stored)",
                 ["chat", "-Q", "-q", "Continue.", "--resume", facts["recent"]], [{"text": "Continued."}])
        # Then both sides on the fake model, in a folder that exists, so the rebuilt prompts can be compared:
        # the sessions' recorded folder and model are rewritten on both copies (main refuses -m/--provider on
        # a resume: the session keeps its launch policy).
        for side in [b.new] + ([b.main] if b.main else []):
            relocate(profile_dir(side.home, profile) / "state.db", side.cwd)
        chat = ["chat", "-Q", "-q"]
        run_turn(b, profile, "chat --resume <recent>", [*chat, "Continue.", "--resume", facts["recent"]],
                 [{"text": "Continued."}])
        run_turn(b, profile, "chat --continue", [*chat, "Continue.", "--continue"], [{"text": "Continued."}])
        run_turn(b, profile, "session_search <word>", [*chat, "Search my sessions.", "--resume", facts["recent"]],
                 [{"tool_calls": [{"name": "session_search", "arguments": {"query": facts["word"]}}]},
                  {"text": "Found."}], every=True)
        run_turn(b, profile, "compaction of <longest>", [*chat, "Continue.", "--resume", facts["longest"]],
                 [{"text": "Continued."}], sets=[("model.context_length", "64000"),
                                                 ("compression.threshold_tokens", "8000")], every=True)


def stop_strays(home: Path) -> None:
    """Terminate any process left running with HERMES_HOME on this copy (main's one-shot gateway)."""
    import signal

    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            environ = (entry / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if f"HERMES_HOME={home}".encode() in environ or f"BENCH_HOME={home}".encode() in environ:
            with contextlib.suppress(OSError):
                os.kill(int(entry.name), signal.SIGTERM)


def loopback_only() -> list[str]:
    """A new network namespace with loopback up, then a nested user namespace mapping back to our own
    uid so hermes runs as the user, not as namespace root."""
    uid, gid = os.getuid(), os.getgid()
    return ["unshare", "-rn", "sh", "-c",
            f'ip link set lo up && exec unshare --user --map-user={uid} --map-group={gid} "$@"', "sh"]


def turn_inside(hermes: list[str]) -> int:
    """Inside the namespace: start the fake provider with the script, point the profile's model at it with
    the hermes under test's own `config set` (and any further sets), run the argv, print its output."""
    log = Path(os.environ["COMPAT_TURN_LOG"])
    script = log.with_suffix(".script.json")
    script.write_text(os.environ.get("COMPAT_TURN_SCRIPT") or json.dumps([{"text": "Hello from the fake provider."}]))
    argv = json.loads(os.environ.get("COMPAT_TURN_ARGV") or '["-z", "Say hello."]')
    sets = [tuple(pair) for pair in json.loads(os.environ.get("COMPAT_TURN_SETS") or "[]")]
    fake = subprocess.Popen([sys.executable, str(FAKE_PROVIDER), "--script", str(script), "--log", str(log),
                             "--port", str(FAKE_PORT)], stdout=subprocess.PIPE, text=True)
    try:
        assert fake.stdout is not None
        port = json.loads(fake.stdout.readline())["port"]
        env = dict(os.environ)
        provider = _configured_provider(hermes) if os.environ.get("COMPAT_KEEP_PLUGIN_PROVIDER") else ""
        if provider in PLUGIN_CLIS:
            # The stand-in learns its log from its wrapper: a build may pass children only an allowlist.
            variable, program = PLUGIN_CLIS[provider]
            wrapper = log.with_suffix(".cli.sh")
            wrapper.write_text(f"#!/bin/sh\nFAKE_CLAUDE_LOG={shlex.quote(str(log.with_suffix('.cli.jsonl')))} "
                               f"exec {shlex.quote(sys.executable)} {shlex.quote(str(program))} \"$@\"\n")
            wrapper.chmod(0o755)
            env[variable] = str(wrapper)
            settings = list(sets)
        else:
            settings = [("model.provider", "custom"), ("model.base_url", f"http://127.0.0.1:{port}/v1"),
                        ("model.default", "fake-model"), ("model.api_key", "fake-key"), *sets]
        for key, value in settings:
            subprocess.run([*hermes, "config", "set", key, value], capture_output=True, timeout=120,
                           stdin=subprocess.DEVNULL)
        done = subprocess.run([*hermes, *argv], capture_output=True, text=True, errors="replace",
                              timeout=540, stdin=subprocess.DEVNULL, env=env)
        sys.stdout.write(done.stdout)
        sys.stderr.write(done.stderr)
        return done.returncode
    finally:
        fake.terminate()
        fake.wait()


def _configured_provider(hermes: list[str]) -> str:
    """The profile's `model.provider`, read from the config file the hermes under test names."""
    done = subprocess.run([*hermes, "config", "path"], capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)
    try:
        text = Path(done.stdout.strip().splitlines()[-1]).read_text(errors="replace")
    except (OSError, IndexError):
        return ""
    found = re.search(r"^model:[ \t]*\n(?:[ \t]+.*\n|[ \t]*\n)*?[ \t]+provider:[ \t]*['\"]?([\w.-]+)", text, re.M)
    return found.group(1) if found else ""


def turn_bodies(log: Path, side: Side, every: bool) -> str:
    """The first request that carried tools (or, *every*, each model request in order: summaries too): its
    system prompt as plain lines, then the rest of the body pretty-printed, with the side's home and
    working directory and the session ids it minted normalized."""
    if not log.exists():
        return "<no request>\n"
    out = []
    for line in log.read_text().splitlines():
        body = json.loads(line)["body"]
        if not body.get("tools") and not every:
            continue
        if not isinstance(body, dict) or not (body.get("messages") or body.get("input")):
            continue  # a model-metadata probe (`/v1/models`, `/api/show`): `main` asks them, this build does not
        messages = body.get("messages") or []
        system = ""
        if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
            system = messages[0]["content"]
            body = {**body, "messages": [{"role": "system", "content": "<below>"}, *messages[1:]]}
        out.append("--- system ---\n" + system + "\n--- body ---\n" + json.dumps(body, indent=1, sort_keys=True,
                                                                               ensure_ascii=False) + "\n")
        if not every:
            break
    text = "".join(out) or "<no request with tools>\n"
    text = text.replace(str(side.home), "$HERMES_HOME").replace(str(side.cwd), "$CWD")
    return re.sub(r"\b\d{8}_\d{6}_[0-9a-f]{6}\b", "<sid>", text)


def copy_home(fixture: Path, where: Path) -> Path:
    copy = where / fixture.name
    where.mkdir(parents=True, exist_ok=True)
    if copy.exists():
        shutil.rmtree(copy)
    subprocess.run(["cp", "-a", "--reflink=auto", str(fixture), str(copy)], check=True)
    return copy


def one_home(fixture: Path, args: argparse.Namespace) -> dict[str, object]:
    scratch: Path = args.scratch
    cwd = scratch / "cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    new = Side("new", shlex.split(args.hermes), copy_home(fixture, scratch / "new"), args.offline, cwd)
    main = Side("main", shlex.split(args.main), copy_home(fixture, scratch / "main"), args.offline, cwd) \
        if args.main else None
    profiles = [p for p in profiles_of(new.home) if not args.profile or p in args.profile]
    before = {s.name: snapshot(s.home) for s in (new, main) if s}
    b = Battery(fixture.name, new, main, scratch)
    report: dict[str, object] = {"home": fixture.name, "profiles": profiles}
    if "read" in args.battery:
        battery_read(b, profiles, args.only)
        report["changed_by_read_commands"] = {s.name: changes(before[s.name], snapshot(s.home))
                                              for s in (new, main) if s}
    if "config" in args.battery:
        battery_config(b, profiles)
    if "profiles" in args.battery:
        battery_profiles(b, profiles)
    # Sessions before the one-shot turns: a turn adds a session of its own on each side (different ids),
    # which would become "the most recent" and what `--continue` picks.
    if "sessions" in args.battery:
        b.sessions_limit = args.sessions_profiles
        battery_sessions(b, profiles)
    if "turn" in args.battery:
        b.set_aside_state = args.set_aside_state_db
        b.keep_plugin_provider = args.keep_plugin_provider
        battery_turn(b, profiles)
    report["results"] = [asdict(r) for r in b.results]
    (scratch / f"report-{fixture.name}.json").write_text(json.dumps(report, indent=1))
    if not args.keep:
        for side in (new, main):
            if side:
                stop_strays(side.home)
                # A process stopping as we delete may remove its own pid file first: that is not an error.
                shutil.rmtree(side.home, onexc=_gone_is_fine)
    return report


def _gone_is_fine(_function: object, _path: str, error: BaseException) -> None:
    if not isinstance(error, FileNotFoundError):
        raise error


def summarize(reports: list[dict[str, object]], compare: bool) -> int:
    total = bad = 0
    for report in reports:
        results = report["results"]
        assert isinstance(results, list)
        counts: dict[str, int] = {}
        for r in results:
            counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        total += len(results)
        bad += len(results) - counts.get("ok", 0)
        verdicts = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
        line = f"{report['home']}: {len(report['profiles'])} profiles, {verdicts}"
        if compare:
            line += f"; same as main {sum(1 for r in results if r['same'])} of {len(results)}"
        print(line)
        changed = report.get("changed_by_read_commands")
        if isinstance(changed, dict):
            for side, ch in changed.items():
                print(f"  read commands on {side}: created {len(ch['created'])}, modified {len(ch['modified'])}, "
                      f"deleted {len(ch['deleted'])} files")
            if "main" in changed:  # what only the rewrite touched: the writes main does not intend
                only = {kind: sorted(set(changed["new"][kind]) - set(changed["main"][kind])) for kind in changed["new"]}
                for kind, names in only.items():
                    shapes = sorted({re.sub(r"^profiles/[^/]+/", "profiles/<p>/", re.sub(r"[^/]+$", "*", n))
                                     for n in names})
                    if names:
                        print(f"  only the rewrite {kind} {len(names)}: {', '.join(shapes)[:300]}")
    by_command: dict[tuple[str, str, str], int] = {}
    for report in reports:
        for r in report["results"]:  # type: ignore[union-attr]
            if r["verdict"] != "ok":
                key = (re.sub(r"<bak-\d+>", "<bak>", r["command"]), r["verdict"], r["first_error"])
                by_command[key] = by_command.get(key, 0) + 1
    for (command, verdict, error), count in sorted(by_command.items(), key=lambda item: (-item[1], item[0])):
        print(f"  {count:3d}x  {verdict:9s} hermes {command}" + (f"   {error}" if error else ""))
    if compare:
        differ: dict[str, list[int]] = {}
        for report in reports:
            for r in report["results"]:  # type: ignore[union-attr]
                key = re.sub(r"<bak-\d+>", "<bak>", r["command"])
                cell = differ.setdefault(key, [0, 0])
                cell[0 if r["same"] else 1] += 1
        print("same/different from main, by command:")
        for command, (same, diff) in sorted(differ.items()):
            print(f"  {same:3d} same {diff:3d} different  hermes {command}")
    print(f"PASS: {total - bad} of {total}")
    return 0 if bad == 0 else 1


def recompare(scratch: Path) -> int:
    """Compare a stored run's outputs again with today's NAMED rows (no hermes is run); rewrite the report
    and the diffs, print the summary."""
    reports = json.loads((scratch / "report.json").read_text())
    for report in reports:
        for r in report["results"]:
            if r["same"] is None or r["command"].startswith(("-z", "chat ", "session_search", "compaction",
                                                             "config.yaml after")):
                continue  # request bodies and files are compared at run time
            key = re.sub(r"[^A-Za-z0-9.]+", "", r["command"])
            files = [next((f for f in (scratch / "out" / side / report["home"] / r["profile"]).glob("*.txt")
                           if re.sub(r"[^A-Za-z0-9.]+", "", f.stem) == key), None) for side in ("new", "main")]
            if files[0] is None or files[1] is None:
                continue
            name = files[0].stem
            texts = [named(f.read_text())[0] for f in files if f is not None]
            r["same"] = texts[0] == texts[1]
            diff = scratch / "diff" / report["home"] / r["profile"] / f"{name}.diff"
            if r["same"]:
                diff.unlink(missing_ok=True)
            else:
                diff.parent.mkdir(parents=True, exist_ok=True)
                diff.write_text("".join(difflib.unified_diff(texts[1].splitlines(True), texts[0].splitlines(True),
                                                             "main", "rewrite", n=2)))
    (scratch / "report.json").write_text(json.dumps(reports, indent=1))
    return summarize(reports, True)


def main() -> int:
    if sys.argv[1:2] == ["--turn-inside"]:
        return turn_inside(sys.argv[2:])
    if sys.argv[1:2] == ["--recompare"]:
        return recompare(Path(sys.argv[2]))
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--hermes", required=True)
    parser.add_argument("--main", help="main's hermes command: compare every output with it")
    parser.add_argument("--offline", action="store_true", help="run hermes in a network namespace with no network")
    parser.add_argument("--battery", default="read", type=lambda s: s.split(","))
    parser.add_argument("--home", action="append")
    parser.add_argument("--profile", action="append")
    parser.add_argument("--only", action="append", help="a read command to run, e.g. 'status'")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--sessions-profiles", type=int, default=2,
                        help="sessions battery: the profiles with the largest state.db, per home")
    parser.add_argument("--set-aside-state-db", action="store_true",
                        help="turn battery: move each profile's state.db aside first (both sides start a fresh one)")
    parser.add_argument("--keep-plugin-provider", action="store_true",
                        help="turn battery: a profile on a plugin provider with a stand-in keeps that provider")
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    homes = [p for p in sorted(args.fixtures.iterdir()) if p.is_dir() and (not args.home or p.name in args.home)]
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        reports = list(pool.map(lambda h: one_home(h, args), homes))
    (args.scratch / "report.json").write_text(json.dumps(reports, indent=1))
    return summarize(reports, bool(args.main))


if __name__ == "__main__":
    sys.exit(main())
