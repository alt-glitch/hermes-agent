"""`hermes profile list`, differential: generated homes through the original code and through new code.

Each seed builds one home (assorted `model` shapes, display names, distributions, alias wrappers,
shells, tombstones, sticky profile, `-p`, HERMES_HOME at a profile, shared bot tokens, run-elsewhere
markers) and one gateway scenario backed by real helper processes whose command line reads as a
gateway. New code runs first and must leave the tree as it found it; main runs after, and writes
only where it warns about a broken config.yaml or a missing sticky profile. stdout, stderr and exit
code must be identical.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
# The helpers are stub children this test reaps: gateway-shaped command lines, nothing listening.
pytestmark = requires_main

NAMES = ["work", "coder", "a1", "ops_2", "this-profile-name-is-longer-than-26-chars", "zeta"]
BROKEN = ["model: [unclosed\n", "- top\n- level\n"]
MODELS = [None, "gpt-4o", "anthropic/claude-sonnet-4-5-20250929-extended", "模型-ü", {"default": "opus"}, ["listed"],
          {"model": "m2", "provider": "p"}, {"default": "", "model": "fallback"}, {"provider": "only"}, "model: on\n",
          {"default": "x" * 40}, "platforms:\n  telegram:\n    token: ' 9:z '\n", *BROKEN]
GATEWAYS = ["none", "lock", "pid-no-lock", "state", "state-stopped", "dead", "not-gateway", "other-profile",
            "start-mismatch", "home-mismatch", "served", "served-blank", "multiplex-flag", "foreign-pidns", "bare-pid",
            "launcher"]
HELPER = "import fcntl, os, time\nif os.environ['LOCK']:\n    f = open(os.environ['LOCK'], 'a+')\n" \
         "    fcntl.flock(f, fcntl.LOCK_EX)\nprint('ready', flush=True)\ntime.sleep(600)\n"
# Shaped like the POSIX launcher old Hermes publishes (`python -I -c <source> ARGV`), minus the import.
LAUNCHER = "import os, re, sys\n" + HELPER.replace(
    "time.sleep(600)", "if False:\n    from hermes_cli.main import main\ntime.sleep(600)\nsys.exit(main())")
STAMP = r"\d{8}-\d{6}"
MARKERS = ("config.yaml", ".env", "SOUL.md", "profile.yaml")


def write(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def config(rng: random.Random) -> str:
    value = rng.choice(MODELS)
    return value if isinstance(value, str) and value.endswith("\n") else "model: " + json.dumps(value) + "\n"


def build(rng: random.Random, case: Path) -> tuple[dict[str, str], list[str], list[str]]:
    """Returns the environment, argv and live profiles."""
    root, bin_dir = case / "h", case / "u" / ".local" / "bin"
    write(root / "config.yaml", config(rng)) if rng.random() < 0.8 else root.mkdir(parents=True)
    named = sorted(rng.sample(NAMES, rng.randint(0, 4)))
    for name in named:
        home = root / "profiles" / name
        home.mkdir(parents=True)
        marker = rng.choice([*MARKERS, "none"])
        if marker != "none":
            write(home / marker, config(rng) if marker == "config.yaml" else "")
        if rng.random() < 0.4:
            shown = rng.choice(["Wörk Bot", name, "7"])
            write(home / "profile.yaml", f"display_name: {shown}\n")
        if rng.random() < 0.3:
            kit = rng.choice(["name: kit\nversion: 1.10\n", "name: kit\n", "name: ''\n", "- x\n"])
            write(home / "distribution.yaml", kit)
        if (tomb := rng.choice([None, None, b"incomplete\n", b"deleted\n"])) is not None:
            write(root / "profiles" / ".deleted" / name, tomb)
        pick = rng.choice(["none", "own", "custom", "both"])
        if pick in ("own", "both"):
            write(bin_dir / name, f"#!/bin/sh\nexec hermes -p {name} \"$@\"\n")
        if pick in ("custom", "both"):
            write(bin_dir / f"x{name[:3]}", f"#!/bin/sh\nexec hermes -p {name.upper()} \"$@\"\n")
    write(root / "profiles" / ".deleted" / "gone", b"deleted\n") if rng.random() < 0.3 else None
    write(bin_dir / "tool", b"\x7fELF\x02\x01\x01\x00\xff\xfe hermes -p work")
    write(bin_dir / "w.sh", "hermes -p work\n")
    if rng.random() < 0.3:
        host_record(rng, case / "u" / ".local" / "state" / "hermes" / "gateway-locks")
    if named and rng.random() < 0.5:
        token = rng.choice(["TELEGRAM_BOT_TOKEN=123:abc\n", "export SLACK_BOT_TOKEN='xoxb 1'\nDISCORD_BOT_TOKEN=d\n"])
        write(root / ".env", token)
        write(root / "profiles" / named[0] / ".env", token)
        write(root / "profiles_run_elsewhere" / f"{named[0]}.json", "{}") if rng.random() < 0.3 else None
    live = [n for n in named if not (root / "profiles" / ".deleted" / n).exists()
            and any((root / "profiles" / n / m).exists() for m in MARKERS)]
    env, argv = dict(CAPTURE, HOME=str(case / "u"), HERMES_HOME=str(root)), ["profile", "list"]
    mode = rng.choice(["plain", "plain", "sticky", "flag", "env-profile", "sticky-missing"]) if live else "plain"
    if mode in ("sticky", "sticky-missing"):
        name = live[0] if mode == "sticky" else "nobody"
        write(root / "active_profile", rng.choice(["", "﻿"]) + name + rng.choice(["\n", "\r\n"]))
    if mode == "flag":
        argv = ["-p", live[-1], *argv]
    if mode == "env-profile":
        env["HERMES_HOME"] = str(root / "profiles" / live[0])
    return env, argv, ["default", *live]


HOST_RECORDS = ["dead-pid", "lock-free", "no-lock-file", "old-protocol", "unstamped", "garbage", "role-unknown"]


def host_record(rng: random.Random, locks: Path) -> None:
    """A machine-wide host-gateway record that names no live owner, in one of the shapes a crashed,
    old or broken writer leaves (both trees must then ignore it)."""
    shape = rng.choice(HOST_RECORDS)
    dead = subprocess.Popen(["true"])
    dead.wait()
    record = {"role": "gateway", "home": str(locks), "pid": dead.pid, "createTime": 1.5, "startTime": 7,
              "bootEpoch": "", "protocolVersion": 1, "profiles": ["default"]}
    if shape in ("lock-free", "no-lock-file", "old-protocol", "unstamped", "role-unknown"):
        record["pid"] = os.getpid()  # alive, yet still no owner for another reason
    record.update({"old-protocol": {"protocolVersion": 0}, "unstamped": {"createTime": None, "startTime": None},
                   "role-unknown": {"role": "web"}}.get(shape, {}))
    write(locks / "host-gateway.json", "{not json" if shape == "garbage" else json.dumps(record))
    if shape != "no-lock-file":
        write(locks / "host-gateway.lock", "")


def spawn(case: Path, profile: str | None, lock: Path | None, launcher: bool) -> subprocess.Popen:
    write(case / "bin" / "hermes", HELPER)
    program = ["-c", LAUNCHER] if launcher else [str(case / "bin" / "hermes")]
    argv = [sys.executable, *program, *(["-p", profile] if profile else []), "gateway", "run"]
    proc = subprocess.Popen(argv, env={"LOCK": str(lock or "")}, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline() == "ready\n"
    return proc


def gateway(rng: random.Random, case: Path, live: list[str], procs: list[subprocess.Popen]) -> None:
    """One gateway scenario: records in the target's home naming a real process."""
    scenario, target, root = rng.choice(GATEWAYS), rng.choice(live), case / "h"
    if scenario == "none":
        return
    owner = "default" if scenario in ("served", "served-blank", "multiplex-flag") else target
    home = root if owner == "default" else root / "profiles" / owner
    held = scenario not in ("pid-no-lock", "state", "state-stopped", "dead", "not-gateway")
    flag = "other" if scenario == "other-profile" else None if owner == "default" else owner
    if scenario == "not-gateway":
        proc = subprocess.Popen(["sleep", "600"])
    else:
        proc = spawn(case, flag, home / "gateway.lock" if held else None, scenario == "launcher")
    procs.append(proc)
    started = int(Path(f"/proc/{proc.pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
    if scenario == "dead":
        proc.kill(), proc.wait()
    record = {"pid": proc.pid, "kind": "hermes-gateway", "argv": ["hermes", "gateway", "run"], "hermes_home": str(home),
              "start_time": started + (5000 if scenario == "start-mismatch" else 0)}
    tweaks = {"home-mismatch": {"hermes_home": str(case / "elsewhere")}, "foreign-pidns": {"pidns": "1"}}
    record.update(tweaks.get(scenario, {}))
    if scenario.startswith("state") or scenario in ("dead", "not-gateway"):
        phase = "stopped" if scenario == "state-stopped" else "running"
        write(home / "gateway_state.json", json.dumps(dict(record, gateway_state=phase)))
    else:
        write(home / "gateway.pid", str(proc.pid) if scenario == "bare-pid" else json.dumps(record))
    if scenario in ("served", "served-blank"):
        roster = [n.upper() for n in live if n != "default"] + (["  "] if scenario == "served-blank" else [])
        write(root / "gateway_state.json", json.dumps(dict(record, gateway_state="running", served_profiles=roster)))
    if scenario == "multiplex-flag":
        write(root / "config.yaml", "gateway:\n  multiplex_profiles: true\n")


def snapshot(case: Path) -> dict[str, bytes]:
    return {str(p): (p.read_bytes() if p.is_file() else b"") for p in sorted(case.rglob("*"))}


def restore(case: Path, before: dict[str, bytes]) -> None:
    """Undo what a handed-over run wrote (the old code writes skeleton dirs and config backups)."""
    for path in sorted(case.rglob("*"), reverse=True):
        if str(path) not in before:
            path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
        elif path.is_file() and path.read_bytes() != before[str(path)]:
            path.write_bytes(before[str(path)])


def run(argv: list[str], env: dict[str, str], new: bool) -> tuple[str, str, int]:
    if new:
        command, cwd, env = [str(NEW), *argv], Path(__file__).resolve().parents[2], dict(env)
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env = dict(env, **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    return re.sub(STAMP, "<stamp>", done.stdout), re.sub(STAMP, "<stamp>", done.stderr), done.returncode


@pytest.mark.parametrize("seed", range(int(os.environ.get("PROFILE_DIFF_CASES", "40"))))
def test_profile_list_matches_original(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    env, argv, live = build(rng, tmp_path)
    procs: list[subprocess.Popen] = []
    try:
        gateway(rng, tmp_path, live, procs)
        before = snapshot(tmp_path)
        new = run(argv, env, new=True)
        handed_over = snapshot(tmp_path) != before  # only the old code writes
        restore(tmp_path, before)
        old = run(argv, env, new=False)
        assert new == old
        causes = ("has a formatting error", "no longer exists")  # a broken config.yaml, a missing sticky profile
        assert not handed_over or any(c in old[1] for c in causes), "new code wrote, or handed over without cause"
    finally:
        for proc in procs:
            proc.kill()
            proc.wait()


NOT_BUILT = {  # forms of `profile list` this build does not have yet, and the file that brings each about
    "duplicate key in the own config.yaml": ("h/config.yaml", "a: 1\na: 2\n"),
    "live host-gateway record": ("u/.local/state/hermes/gateway-locks/host-gateway.json", None),
    "${VAR} in a bot token": ("h/profiles/work/.env", "TELEGRAM_BOT_TOKEN=${T}\n"),
    "profile plugins and a shared token": ("h/profiles/work/plugins/p/plugin.yaml", "name: p\n"),
    "inline-source gateway": ("h/gateway.pid", None),
}


@pytest.mark.parametrize("name", NOT_BUILT)
def test_forms_not_built_say_so_and_write_nothing(name: str, tmp_path: Path) -> None:
    for home in ("h", "h/profiles/work"):
        write(tmp_path / home / ".env", "TELEGRAM_BOT_TOKEN=1:a\n")
    relative, text = NOT_BUILT[name]
    procs = []
    if text is None:  # a live process holding the lock: `python -c SRC gateway run` is not a launcher this port knows
        host = relative.endswith(".json")
        lock = tmp_path / (relative.replace(".json", ".lock") if host else "h/gateway.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        procs.append(subprocess.Popen([sys.executable, "-c", HELPER, "gateway", "run"], stdout=subprocess.PIPE,
                                      text=True, env={"LOCK": str(lock)}))
        assert procs[0].stdout.readline() == "ready\n"
        text = str(procs[0].pid) if relative.endswith(".pid") else json.dumps(
            {"role": "gateway", "pid": procs[0].pid, "startTime": 1, "protocolVersion": 1})
    write(tmp_path / relative, text)
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(tmp_path / "h"))
    try:
        before = snapshot(tmp_path)
        _, err, code = run(["profile", "list"], env, new=True)
        assert (code, "not in this build" in err) == (69, True)
        assert snapshot(tmp_path) == before
    finally:
        for proc in procs:
            proc.kill()
            proc.wait()


# --- the other `hermes profile` commands: one prepared home, both trees, stdout/stderr/exit and files ---------
#
# The case is built once and copied aside; each run starts from an identical copy at the same path, so paths in
# output agree. Files main's startup writes on any command (the home skeleton, logs, install records, launcher
# shims, the `good` config backup, the home's mode) are learned by running main's read-only `profile list` on the
# same copy and left out of the comparison: they are not what the command under test does.

Tree = dict[str, tuple]


def tree(case: Path) -> Tree:
    """Every entry under *case*: kind, mode and content (a link's target; an archive's members)."""
    found: Tree = {}
    for path in sorted(case.rglob("*")):
        key = re.sub(STAMP, "<stamp>", str(path.relative_to(case)))
        if path.is_symlink():
            found[key] = ("link", os.readlink(path))
        elif path.is_dir():
            found[key] = ("dir", path.stat().st_mode & 0o777)
        else:
            data = path.read_bytes()
            found[key] = ("file", path.stat().st_mode & 0o777, members(data) if path.name.endswith(".tar.gz") else data)
    return found


def members(data: bytes) -> tuple:
    """A tar.gz as its members (name, kind, mode, content), not its bytes: gzip and tar stamp the time."""
    import io
    import tarfile

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        return tuple(sorted((m.name, m.type, m.mode, archive.extractfile(m).read() if m.isfile() else m.linkname)
                            for m in archive.getmembers()))


def run_in(case: Path, argv: list[str], new: bool, *, env: dict[str, str] | None = None,
           stdin: str = "") -> tuple[str, str, int]:
    """One `hermes` run in *case* (`h` is HERMES_HOME, `u` the account home, `w` the working directory)."""
    base = dict(CAPTURE, HOME=str(case / "u"), HERMES_HOME=str(case / "h"), **(env or {}))
    if new:
        command, cwd = [str(NEW), *argv], case / "w"
    else:
        extra = environment()
        command, cwd = [str(hermes()), *argv], case / "w"
        base.update({k: extra[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    cwd.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(command, env=base, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=120,
                          check=False)
    return re.sub(STAMP, "<stamp>", done.stdout), re.sub(STAMP, "<stamp>", done.stderr), done.returncode


def reset(case: Path, pristine: Path) -> None:
    import shutil

    for path in (case,):
        if path.exists():
            subprocess.run(["chmod", "-R", "u+rwX", str(path)], check=False)
            shutil.rmtree(path)
    shutil.copytree(pristine, case, symlinks=True)


def both(tmp_path: Path, prepare, argv: list[str], *, env: dict[str, str] | None = None, stdin: str = "",
         normalize=None) -> tuple[tuple, Tree]:
    """Run *argv* through new code and main from the same prepared home; assert they agree. Returns new code's
    output and the entries it changed. *normalize* maps (output, tree) before comparing (for values that
    differ by nature: random ids, times)."""
    import shutil

    case, pristine = tmp_path / "case", tmp_path / "pristine"
    case.mkdir()
    for part in ("h", "u", "w"):
        (case / part).mkdir()
    prepare(case)
    shutil.copytree(case, pristine, symlinks=True)
    start = tree(case)
    new_out = run_in(case, argv, True, env=env, stdin=stdin)
    new_tree = tree(case)
    reset(case, pristine)
    run_in(case, [*argv[:argv.index("profile")], "profile", "list"], False, env=env)  # with the same -p
    noise = {k for k, v in tree(case).items() if start.get(k) != v}  # added or changed (the home's mode)
    reset(case, pristine)
    old_out = run_in(case, argv, False, env=env, stdin=stdin)
    old_tree = {k: v for k, v in tree(case).items() if k not in noise}
    new_tree = {k: v for k, v in new_tree.items() if k not in noise}
    if normalize is not None:
        new_out, new_tree = normalize(new_out, new_tree)
        old_out, old_tree = normalize(old_out, old_tree)
    assert new_out == old_out
    changed = {k: v for k, v in new_tree.items() if start.get(k) != v}
    assert changed == {k: v for k, v in old_tree.items() if start.get(k) != v}
    assert set(new_tree) == set(old_tree), "entries added or removed differ"
    return new_out, changed


def home_with(*named: str, sticky: str | None = None, root_config: str = "model: gpt-4o\n"):
    """A prepare function: a root with config and SOUL.md, and each named profile with its own."""

    def prepare(case: Path) -> None:
        write(case / "h" / "config.yaml", root_config)
        write(case / "h" / "SOUL.md", "root soul\n")
        for name in named:
            write(case / "h" / "profiles" / name / "config.yaml", f"model: m-{name}\n")
            write(case / "h" / "profiles" / name / "SOUL.md", f"{name} soul\n")
        if sticky:
            write(case / "h" / "active_profile", sticky + "\n")

    return prepare


def tomb(case: Path, name: str, record: bytes) -> None:
    write(case / "h" / "profiles" / ".deleted" / name, record)


def home_where(*steps):
    """A prepare function that runs `home_with` then each step on the case."""
    base, rest = steps[0], steps[1:]

    def prepare(case: Path) -> None:
        base(case)
        for step in rest:
            step(case)

    return prepare


USE = {
    "a profile": (home_with("work"), ["profile", "use", "work"]),
    "typed in capitals": (home_with("work"), ["profile", "use", "  Work "]),
    "default by name": (home_with("work", sticky="work"), ["profile", "use", "default"]),
    "Default in capitals": (home_with("work", sticky="work"), ["profile", "use", "DEFAULT"]),
    "missing": (home_with("work"), ["profile", "use", "nope"]),
    "invalid": (home_with(), ["profile", "use", "Bad Name!"]),
    "blank": (home_with(), ["profile", "use", "  "]),
    "reserved": (home_with(), ["profile", "use", "hermes"]),
    "half deleted": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n")),
                     ["profile", "use", "work"]),
    "a shell with no identity": (home_where(home_with(), lambda c: (c / "h/profiles/ghost").mkdir(parents=True)),
                                 ["profile", "use", "ghost"]),
    "from inside a profile": (home_with("work", "coder"), ["-p", "coder", "profile", "use", "work"]),
}


@pytest.mark.parametrize("case", USE)
def test_profile_use_matches_original(case: str, tmp_path: Path) -> None:
    prepare, argv = USE[case]
    both(tmp_path, prepare, argv)


# Main's create also prints the outcome of installing the catalog's default plugins (here it fails: no network)
# and crashes on a `model:` written as a string; it leaves its .env lock and a `good` config backup inside the
# new profile. None of that is the create itself (see the report's intended differences).
MAIN_ONLY_LINES = ("⚠ default plugins:", "⚠ model inherit: 'str' object has no attribute 'get'")


def without_main_internals(out: tuple, entries: Tree) -> tuple[tuple, Tree]:
    stdout = "".join(line for line in out[0].splitlines(keepends=True) if not line.startswith(MAIN_ONLY_LINES))
    kept = {k: v for k, v in entries.items()
            if not re.fullmatch(r"h/profiles/[^/]+/(\.env\.lock|backups(/.*)?)", k)}
    return (stdout, *out[1:]), kept


def env_file(text: str, where: str = "h"):
    return lambda case: write(case / where / ".env", text)


KEYS = ("OPENAI_API_KEY=sk-1\nexport TELEGRAM_BOT_TOKEN=1:a\r\nSLACK_ALLOWED_USERS=u1\n"
        "GATEWAY_ALLOW_ALL_USERS=true\n# note\n")
CREATE = {
    "plain, string model, keys and bots": (home_where(home_with(root_config="model: gpt-4o\n"), env_file(KEYS)),
                                           ["profile", "create", "work"]),
    "mapping model, no .env": (home_with(root_config="model:\n  default: x\n  provider: openai\n"),
                               ["profile", "create", "Work", "--no-alias"]),
    "no skills, a description": (home_where(home_with(), env_file("A=1\n")),
                                 ["profile", "create", "work", "--no-alias", "--no-skills", "--description",
                                  "  Does: things, well. "]),
    "no credentials": (home_where(home_with(), env_file(KEYS)), ["profile", "create", "work", "--no-credentials"]),
    "isolated auth with no logins anywhere": (home_with(), ["profile", "create", "work", "--isolated-auth"]),
    "only bot lines in .env": (home_where(home_with(), env_file("DISCORD_BOT_TOKEN=x\n")),
                               ["profile", "create", "work", "--no-alias"]),
    "alias shadows a subcommand": (home_with(), ["profile", "create", "chat"]),
    "alias shadows a system command": (home_with(), ["profile", "create", "ls"]),
    "from inside a profile": (home_where(home_with("coder"), env_file("CODER_KEY=1\n", "h/profiles/coder")),
                              ["-p", "coder", "profile", "create", "work", "--no-alias"]),
    "no root config at all": (lambda case: None, ["profile", "create", "work", "--no-alias"]),
    "taken": (home_with("work"), ["profile", "create", "work"]),
    "half deleted": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n")),
                     ["profile", "create", "work"]),
    "a shell with no identity": (home_where(home_with(), lambda c: (c / "h/profiles/work/skills").mkdir(parents=True)),
                                 ["profile", "create", "work"]),
    "a deleted name's empty shell": (home_where(home_with(), lambda c: tomb(c, "work", b"deleted\n"),
                                                lambda c: (c / "h/profiles/work").mkdir(parents=True)),
                                     ["profile", "create", "work", "--no-alias"]),
    "a deleted name": (home_where(home_with(), lambda c: tomb(c, "work", b"deleted\n")),
                       ["profile", "create", "work", "--no-alias"]),
    "default": (home_with(), ["profile", "create", "Default"]),
    "reserved": (home_with(), ["profile", "create", "sudo"]),
    "invalid": (home_with(), ["profile", "create", "my work"]),
    "blank": (home_with(), ["profile", "create", " "]),
    "--no-skills with a clone": (home_with(), ["profile", "create", "work", "--clone", "--no-skills"]),
    "--sync-imports alone": (home_with(), ["profile", "create", "work", "--sync-imports"]),
    "--clone-channels alone": (home_with(), ["profile", "create", "work", "--clone-channels"]),
    "blank --clone-from": (home_with(), ["profile", "create", "work", "--clone-from", " "]),
    "--no-credentials with a clone": (home_with(), ["profile", "create", "work", "--clone", "--no-credentials"]),
}


@pytest.mark.parametrize("case", CREATE)
def test_profile_create_matches_original(case: str, tmp_path: Path) -> None:
    prepare, argv = CREATE[case]
    both(tmp_path, prepare, argv, normalize=without_main_internals)


def test_profile_create_wrapper_names_the_hermes_on_path(tmp_path: Path) -> None:
    """The wrapper runs the `hermes` PATH finds, and with ~/.local/bin on PATH there is no PATH hint."""
    case = tmp_path / "case"
    path = f"{case / 'w' / 'bin'}:{case / 'u' / '.local' / 'bin'}:/usr/bin:/bin"

    def prepare(case: Path) -> None:
        home_with()(case)
        write(case / "w" / "bin" / "hermes", "#!/bin/sh\n")
        (case / "w" / "bin" / "hermes").chmod(0o755)

    both(tmp_path, prepare, ["profile", "create", "work"], env={"PATH": path}, normalize=without_main_internals)


# --- export and import: their cases go below this line -------------------------------------------------
