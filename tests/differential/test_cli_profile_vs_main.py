"""`hermes profile list` and bare `hermes profile`, differential: generated homes through the original
code and through new code.

Each seed builds one home (assorted `model` shapes, display names, distributions, alias wrappers,
shells, tombstones, sticky profile, `-p`, HERMES_HOME at a profile, shared bot tokens, run-elsewhere
markers) and one gateway scenario backed by real helper processes whose command line reads as a
gateway. New code runs first and must leave the tree as it found it; main runs after, and writes
only where it warns about a broken config.yaml or a missing sticky profile. stdout, stderr and exit
code must be identical.
"""

import hashlib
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
# main's own opt-out of its default-plugin pass (its tests/conftest.py sets it): main's pass fetches the catalog and
# installs nothing here, this build's enables the defaults it ships; tests/e2e/test_plugins_defaults.py proves it.
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin",
           "HERMES_DISABLE_LAZY_INSTALLS": "1"}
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
    if rng.random() < 0.4:
        argv = argv[:-1]  # bare `hermes profile`: the active profile's summary, read the same way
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


def test_profile_list_with_an_unbound_bot_reference_matches_original(tmp_path: Path) -> None:
    for home in ("h", "h/profiles/work"):
        write(tmp_path / home / ".env", "TELEGRAM_BOT_TOKEN=1:a\n")
    write(tmp_path / "h/profiles/work/.env", "TELEGRAM_BOT_TOKEN=${T}\n")
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(tmp_path / "h"))
    before = snapshot(tmp_path)
    new = run(["profile", "list"], env, new=True)
    assert snapshot(tmp_path) == before
    restore(tmp_path, before)
    assert new == run(["profile", "list"], env, new=False)
    assert new[2] == 0


NOT_BUILT = {  # forms of `profile list` this build does not have yet, and the file that brings each about
    "duplicate key in the own config.yaml": ("h/config.yaml", "a: 1\na: 2\n"),
    "live host-gateway record": ("u/.local/state/hermes/gateway-locks/host-gateway.json", None),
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
        new = run(["profile", "list"], env, new=True)
        if new[2] != 69:  # built since (another lead's merge brought it): it must say what main says
            restore(tmp_path, before)
            assert new == run(["profile", "list"], env, new=False)
            return
        assert "not in this build" in new[1]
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
    """Every entry under *case*: kind, mode and content (a link's target; an archive's members; a
    `state.db`'s identity rows, its sidecars left out)."""
    found: Tree = {}
    for path in sorted(case.rglob("*")):
        key = re.sub(STAMP, "<stamp>", str(path.relative_to(case)))
        if path.name in ("state.db-wal", "state.db-shm"):
            continue
        # The rewrite's bundled-skills sync serializes concurrent starts with an empty lock file beside its
        # manifest (tools, bde94786d2); main has no lock there. Not part of any profile verb.
        if path.name == ".bundled_manifest.lock" and path.parent.name == "skills":
            continue
        if path.is_symlink():
            found[key] = ("link", os.readlink(path))
        elif path.is_dir():
            found[key] = ("dir", path.stat().st_mode & 0o777)
        elif path.name == "state.db" and path.read_bytes().startswith(b"SQLite format 3\0"):
            found[key] = ("file", path.stat().st_mode & 0o777, identity_rows(path))
        else:
            data = path.read_bytes()
            found[key] = ("file", path.stat().st_mode & 0o777, members(data) if path.name.endswith(".tar.gz") else data)
    return found


# What a profile's identity is in a state.db. A table main creates on open and leaves empty is not a row.
IDENTITY_ROWS = {"sessions": "id, session_key, profile_name, origin_json", "gateway_routing": "*",
                 "gateway_heartbeats": "*", "state_meta": "*",
                 "delivery_obligations": "obligation_id, session_key, state, adapter_profile",
                 "telegram_dm_topic_mode": "profile_name, chat_id", "telegram_dm_topic_bindings": "*"}


def identity_rows(path: Path) -> tuple:
    import sqlite3

    conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        dumped = ((t, tuple(sorted(map(repr, conn.execute(f"SELECT {c} FROM {t}"))))) for t, c in IDENTITY_ROWS.items()
                  if t in tables)
        return tuple((t, rows) for t, rows in dumped if rows)
    finally:
        conn.close()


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
         normalize=None, copies: tuple[str, str] | None = None) -> tuple[tuple, Tree]:
    """Run *argv* through new code and main from the same prepared home; assert they agree. Returns new code's
    output and the entries it changed. *normalize* maps (output, tree) before comparing (for values that
    differ by nature: random ids, times). *copies* is (source, clone) for a clone: what main's startup wrote
    into the source is also left out where the clone copied it, and main's setup of the source home (the
    skeleton folders, a config backup, the home's mode) is left out while new code must not touch it."""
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
    if copies is not None:
        noise |= {copies[1] + k[len(copies[0]):] for k in noise if k == copies[0] or k.startswith(copies[0] + "/")}
    old_tree = {k: v for k, v in tree(case).items() if k not in noise}
    new_tree = {k: v for k, v in new_tree.items() if k not in noise}
    if copies is not None:
        def setup(key: str) -> bool:
            inside = key == copies[0] or key.startswith(copies[0] + "/")
            # The clone and its parents below the source (`profiles/`) are the create's own.
            clone = key.startswith(copies[1]) or (key != copies[0] and copies[1].startswith(key + "/"))
            return inside and not clone and (key not in start or start[key][0] == "dir")
        assert all(new_tree.get(k) == start.get(k) for k in new_tree if setup(k)), "new code wrote into the source"
        old_tree = {k: v for k, v in old_tree.items() if not setup(k)}
        new_tree = {k: v for k, v in new_tree.items() if not setup(k)}
    if normalize is not None:
        new_out, new_tree = normalize(new_out, new_tree)
        old_out, old_tree = normalize(old_out, old_tree)
    assert new_out == old_out
    changed = {k: v for k, v in new_tree.items() if start.get(k) != v}
    main_changed = {k: v for k, v in old_tree.items() if start.get(k) != v}
    if copies is None and argv[argv.index("profile") + 1] == "create":
        expect_desktop_sdk(main_changed)
    differing = sorted(k for k in {*changed, *main_changed} if changed.get(k) != main_changed.get(k))
    assert changed == main_changed, [(k, changed.get(k), main_changed.get(k)) for k in differing]
    assert set(new_tree) == set(old_tree), "entries added or removed differ"
    return new_out, changed


def expect_desktop_sdk(expected: Tree) -> None:
    """A fresh profile seeds this release's desktop SDK guide and runnable example.
    Keep main's paths, modes and every other byte, including the rest of the manifest."""
    assert CHECKOUT is not None
    skill = Path("skills/autonomous-ai-agents/hermes-agent")

    def digest(root: Path) -> bytes:
        md5 = hashlib.md5(usedforsecurity=False)
        files = (Path(k) for k, row in expected.items() if row[0] == "file" and k.startswith(f"{root}/"))
        for name in sorted(files):
            md5.update(str(name.relative_to(root)).encode())
            md5.update(expected[str(name)][2])
        return b"hermes-agent:" + md5.hexdigest().encode()

    for manifest in expected:
        if not re.fullmatch(r"h/profiles/[^/]+/skills/\.bundled_manifest", manifest):
            continue
        kind, mode, data = expected[manifest]
        root = Path(manifest).parents[1] / skill

        previous = digest(root)
        assert data.splitlines().count(previous) == 1
        for relative in ("references/desktop-plugins.md", "templates/plugin.js"):
            key = str(root / relative)
            entry = expected[key]
            assert entry[2] == (CHECKOUT / skill / relative).read_bytes()
            expected[key] = (*entry[:2], (Path(__file__).resolve().parents[2] / skill / relative).read_bytes())
        expected[manifest] = (kind, mode, data.replace(previous, digest(root)))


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
# and crashes on a `model:` written as a string; create and rename leave its .env lock, a `good` config backup and
# the Bot Desktop's start lock inside the profile. None of that is the verb itself (see the intended differences).
MAIN_ONLY_LINES = ("⚠ default plugins:", "⚠ model inherit: 'str' object has no attribute 'get'")


def without_main_internals(out: tuple, entries: Tree) -> tuple[tuple, Tree]:
    stdout = "".join(line for line in out[0].splitlines(keepends=True) if not line.startswith(MAIN_ONLY_LINES))
    kept = {k: v for k, v in entries.items()
            if not re.fullmatch(r"h/profiles/[^/]+/(\.env\.lock|backups(/.*)?|bot-desktop(/start\.lock)?)", k)}
    return (stdout, *out[1:]), kept


def env_file(text: str, where: str = "h"):
    return lambda case: write(case / where / ".env", text)


def empty_endpoint(case: Path) -> None:
    write(case / "h/config.yaml", "model: {default: m, provider: lab}\nproviders: {lab: {}}\n")
    write(case / "h/profiles/work/config.yaml", "model: w\n")


KEYS = ("OPENAI_API_KEY=sk-1\nexport TELEGRAM_BOT_TOKEN=1:a\r\nSLACK_ALLOWED_USERS=u1\n"
        "GATEWAY_ALLOW_ALL_USERS=true\n# note\n")
CREATE = {
    "create on a named endpoint": (empty_endpoint, ["profile", "create", "job"]),
    "selected named endpoint": (
        home_with(root_config="model:\n  provider: custom:lab\n  default: x\nproviders:\n"
                  "  other:\n    api: http://127.0.0.1:22/v1\n  lab:\n"
                  "    api: http://127.0.0.1:11434/v1\n    api_key: ${LAB_TOKEN}\n"),
        ["profile", "create", "work", "--no-alias"]),
    "selected legacy endpoint": (
        home_with(root_config="model:\n  provider: custom:lab\n  default: x\ncustom_providers:\n"
                  "- name: Lab\n  base_url: http://127.0.0.1:11434/v1\n  api_key: ${LAB_TOKEN}\n"),
        ["profile", "create", "work", "--no-alias"]),
    "model and voice settings": (
        home_with(root_config="model:\n  provider: openai\n  default: x\ntts:\n  provider: gemini\n"),
        ["profile", "create", "work", "--no-alias"]),
    "voice settings with references": (
        home_with(root_config="tts:\n  provider: openai\n  openai:\n    api_key: ${SPEECH_KEY}\n"
                              "voice:\n  auto_tts: true\nstt:\n  provider: groq\n"),
        ["profile", "create", "work", "--no-alias"]),
    "voice settings without credentials": (
        home_with(root_config="tts:\n  provider: edge\n"),
        ["profile", "create", "work", "--no-credentials", "--no-alias"]),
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


@pytest.mark.parametrize(("launch", "local", "isolated"), [
    ("default", False, True), ("coder", False, True), ("coder", True, False), ("coder", True, True),
])
def test_fresh_profile_copies_the_store_its_source_uses(
    tmp_path: Path, launch: str, local: bool, isolated: bool,
) -> None:
    def prepare(case: Path) -> None:
        home_with("coder")(case)
        for parent in (["h", "h/profiles/coder"] if local else ["h"]):
            key = "synthetic-root" if parent == "h" else "synthetic-local"
            document = {"version": 1, "providers": {}, "credential_pool": {"openrouter": [
                {"id": "static", "auth_type": "api_key", "access_token": key, "request_count": 3}]}}
            write(case / parent / "auth.json", json.dumps(document) + "\n")

    args = ["profile", "create", "work", "--no-alias"]
    if launch != "default":
        args = ["-p", launch, *args]
    if isolated:
        args.append("--isolated-auth")
    both(tmp_path, prepare, args, normalize=without_main_internals)


def test_profile_create_wrapper_names_the_hermes_on_path(tmp_path: Path) -> None:
    """The wrapper runs the `hermes` PATH finds, and with ~/.local/bin on PATH there is no PATH hint."""
    case = tmp_path / "case"
    path = f"{case / 'w' / 'bin'}:{case / 'u' / '.local' / 'bin'}:/usr/bin:/bin"

    def prepare(case: Path) -> None:
        home_with()(case)
        write(case / "w" / "bin" / "hermes", "#!/bin/sh\n")
        (case / "w" / "bin" / "hermes").chmod(0o755)

    both(tmp_path, prepare, ["profile", "create", "work"], env={"PATH": path}, normalize=without_main_internals)


def wrapper(alias: str, profile: str):
    def make(case: Path) -> None:
        write(case / "u" / ".local" / "bin" / alias, f'#!/bin/sh\nexec hermes -p {profile} "$@"\n')
        (case / "u" / ".local" / "bin" / alias).chmod(0o755)

    return make


def skills(name: str, *paths: str):
    """Skill files under a profile's skills/ (`h` alone for the root)."""
    def make(case: Path) -> None:
        for path in paths:
            write(case / "h" / ("" if name == "default" else f"profiles/{name}") / "skills" / path, "x\n")

    return make


def meta(name: str, text: str):
    return lambda case: write(case / "h" / ("" if name == "default" else f"profiles/{name}") / "profile.yaml", text)


SKILLS = ("a/one/SKILL.md", "a/one/references/SKILL.md", "b/two/SKILL.md", ".git/x/SKILL.md", "node_modules/y/SKILL.md")
DIST = "name: kit\nversion: 2\nsource: https://example.com/kit.git\n"
FULL_DIST = ("name: kit\nversion: 1.2.0\ndescription: A kit.\nhermes_requires: '>=0.12'\nauthor: Ann\nlicense: MIT\n"
             "env_requires:\n  - name: KIT_KEY\n    description: the key\n  - name: KIT_MODE\n    required: false\n"
             "    default: true\n  - {name: KIT_LIST, default: [a, b]}\nsource: /src/kit\n"
             "installed_at: '2026-12-01T00:00:00Z'\n")
MANAGE = {
    "delete, confirmed by flag": (home_where(home_with("work", "coder", sticky="work"), wrapper("work", "work"),
                                            skills("work", *SKILLS)), ["profile", "delete", "work", "-y"]),
    "delete, typed confirmation": (home_with("work"), ["profile", "delete", "work"], "work\n"),
    "delete, wrong confirmation": (home_with("work"), ["profile", "delete", "work"], "nope\n"),
    "delete, no answer": (home_with("work"), ["profile", "delete", "work"]),
    "delete a distribution": (home_where(home_with("work"), lambda c: write(c / "h/profiles/work/distribution.yaml",
                                                                            DIST)),
                              ["profile", "delete", "Work", "--yes"]),
    "delete half deleted": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n")),
                            ["profile", "delete", "work", "-y"]),
    "delete a shell": (home_where(home_with(), lambda c: (c / "h/profiles/ghost/x").mkdir(parents=True)),
                       ["profile", "delete", "ghost", "-y"]),
    "delete missing": (home_with(), ["profile", "delete", "nope", "-y"]),
    "delete default": (home_with(), ["profile", "delete", "DEFAULT", "-y"]),
    "delete reserved": (home_with(), ["profile", "delete", "root", "-y"]),
    "delete the profile it runs in": (home_with("work"), ["-p", "work", "profile", "delete", "work", "-y"]),
    "show": (home_where(home_with("work"), wrapper("w2", "work"), skills("work", *SKILLS),
                        meta("work", "display_name: Wörk\n")), ["profile", "show", "work"]),
    "show typed in capitals": (home_where(home_with("work"), meta("work", "display_name: work\n")),
                               ["profile", "show", "WORK"]),
    "show default": (home_where(home_with(root_config="model: {model: m, provider: p}\n"), skills("default", *SKILLS)),
                     ["profile", "show", "default"]),
    "show a distribution, no .env": (home_where(home_with("work"),
                                                lambda c: write(c / "h/profiles/work/distribution.yaml", DIST),
                                                lambda c: (c / "h/profiles/work/SOUL.md").unlink()),
                                     ["profile", "show", "work"]),
    "show missing": (home_with(), ["profile", "show", "nope"]),
    "show invalid": (home_with(), ["profile", "show", "No Way"]),
    "show half deleted": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n")),
                          ["profile", "show", "work"]),
    "alias": (home_with("work"), ["profile", "alias", "work"]),
    "alias, custom name": (home_with("work"), ["profile", "alias", "work", "--name", "wk"]),
    "alias, invalid name": (home_with("work"), ["profile", "alias", "Work"]),
    "alias, collides": (home_with("work"), ["profile", "alias", "work", "--name", "config"]),
    "alias, missing profile": (home_with(), ["profile", "alias", "nope"]),
    "alias remove": (home_where(home_with("work"), wrapper("work", "work")), ["profile", "alias", "work", "--remove"]),
    "alias remove, none": (home_with("work"), ["profile", "alias", "work", "--remove"]),
    "alias remove, orphan": (home_where(home_with(), wrapper("gone", "gone")),
                             ["profile", "alias", "gone", "--remove"]),
    "alias remove, nothing at all": (home_with(), ["profile", "alias", "gone", "--remove"]),
    "alias remove custom, no profile": (home_with(), ["profile", "alias", "gone", "--remove", "--name", "g"]),
    "describe, none set": (home_with("work"), ["profile", "describe", "work"]),
    "describe, auto tag": (home_where(home_with("work"), meta("work", "description: W.\ndescription_auto: true\n")),
                           ["profile", "describe", "work"]),
    "describe --text": (home_where(home_with("work"), meta("work", "display_name: W\ndescription: old\n")),
                        ["profile", "describe", "work", "--text", "  " + "Long words here " * 8]),
    "describe default --text": (home_with(), ["profile", "describe", "default", "--text", "Root: yes"]),
    "describe missing": (home_with(), ["profile", "describe", "nope"]),
    "describe missing --text": (home_with(), ["profile", "describe", "nope", "--text", "x"]),
    "describe invalid": (home_with(), ["profile", "describe", "a b"]),
    "describe, no name": (home_with(), ["profile", "describe"]),
    "describe --all alone": (home_with(), ["profile", "describe", "--all"]),
    "describe --text and --auto": (home_with("work"), ["profile", "describe", "work", "--text", "x", "--auto"]),
    "rename": (home_where(home_with("work", sticky="work"), wrapper("work", "work"),
                          meta("work", "previous_names:\n  - old\n  - ''\n")),
               ["-p", "default", "profile", "rename", "work", "Job"]),  # -p: main's startup writes the sticky home
    "rename, alias collides": (home_with("work"), ["profile", "rename", "work", "cron"]),
    "rename onto a taken name": (home_with("work", "job"), ["profile", "rename", "work", "job"]),
    "rename onto a half-deleted name": (home_where(home_with("work", "job"), lambda c: tomb(c, "job", b"incomplete\n")),
                                        ["profile", "rename", "work", "job"]),
    "rename missing": (home_with(), ["profile", "rename", "nope", "job"]),
    "rename to default": (home_with("work"), ["profile", "rename", "work", "default"]),
    "rename to invalid": (home_with("work"), ["profile", "rename", "work", "a/b"]),
    "rename default": (home_where(home_with(), meta("default", "description: d\n")),
                       ["profile", "rename", "default", "  My Hermes "]),
    "rename default, blank": (home_with(), ["profile", "rename", "Default", " "]),
    "rename default, too long": (home_with(), ["profile", "rename", "default", "x" * 65]),
    "rename a half-deleted profile": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n")),
                                      ["profile", "rename", "work", "job"]),
    "info": (home_where(home_with("work"), lambda c: write(c / "h/profiles/work/distribution.yaml", FULL_DIST)),
             ["profile", "info", "work"]),
    "info, short manifest": (home_where(home_with("work"), lambda c: write(c / "h/profiles/work/distribution.yaml",
                                                                          DIST)), ["profile", "info", "Work"]),
    "info default": (home_where(home_with(), lambda c: write(c / "h/distribution.yaml", DIST)),
                     ["profile", "info", "default"]),
    "info, not a distribution": (home_with("work"), ["profile", "info", "work"]),
    "info missing": (home_with(), ["profile", "info", "nope"]),
    "info invalid": (home_with(), ["profile", "info", "No Way"]),
    "info, manifest not a mapping": (home_where(home_with("work"), lambda c: write(
        c / "h/profiles/work/distribution.yaml", "- a\n- b\n")), ["profile", "info", "work"]),
    "info, manifest without a name": (home_where(home_with("work"), lambda c: write(
        c / "h/profiles/work/distribution.yaml", "version: 1\n")), ["profile", "info", "work"]),
    "info, bad env entry": (home_where(home_with("work"), lambda c: write(
        c / "h/profiles/work/distribution.yaml", "name: k\nenv_requires: [x]\n")), ["profile", "info", "work"]),
}


@pytest.mark.parametrize("case", MANAGE)
def test_profile_manage_verbs_match_original(case: str, tmp_path: Path) -> None:
    prepare, argv, *stdin = MANAGE[case]
    both(tmp_path, prepare, argv, stdin=stdin[0] if stdin else "", normalize=without_main_internals)


# --- delete and rename of homes with session state ---------------------------------------------------------
#
# Each state.db is a real v36 file (new code's schema) holding the profile's identity in every shape: owner tags,
# the `agent:<name>:` namespace, origins, routing entries, receipts in state_meta (one with a credential reference
# its old path stamped), delivery obligations, and the topic tables the gateway creates lazily. Checkpoint stores
# are made by main's own checkpoint code, so their layout is the one users have.

TOPIC_DDL = (
    "CREATE TABLE telegram_dm_topic_mode (profile_name TEXT NOT NULL DEFAULT 'default', chat_id TEXT NOT NULL, "
    "user_id TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, activated_at REAL NOT NULL, updated_at REAL NOT NULL, "
    "has_topics_enabled INTEGER, allows_users_to_create_topics INTEGER, capability_checked_at REAL, "
    "intro_message_id TEXT, pinned_message_id TEXT, PRIMARY KEY (profile_name, chat_id))",
    "CREATE TABLE telegram_dm_topic_bindings (profile_name TEXT NOT NULL DEFAULT 'default', chat_id TEXT NOT NULL, "
    "thread_id TEXT NOT NULL, user_id TEXT NOT NULL, session_key TEXT NOT NULL, session_id TEXT NOT NULL REFERENCES "
    "sessions(id) ON DELETE CASCADE, managed_mode TEXT NOT NULL DEFAULT 'auto', linked_at REAL NOT NULL, "
    "updated_at REAL NOT NULL, PRIMARY KEY (profile_name, chat_id, thread_id))",
)


def state_db(home: str, name: str = "work", *, lazy: bool = False, collide: str | None = None):
    """A prepare step: `h/<home>/state.db` holding profile *name*'s identity (and another profile's rows);
    *lazy* adds the telegram topic tables (made on a /topic opt-in) and delivery obligations."""

    def step(case: Path) -> None:
        import sqlite3

        from hermes.store.sessions import open_state

        where = case / "h" / home
        where.mkdir(parents=True, exist_ok=True)
        open_state(where).close()
        own = str(case / "h" / "profiles" / name)
        conn = sqlite3.connect(where / "state.db", isolation_level=None)
        ns, other = f"agent:{name}:", "agent:coder:"
        for sid, key, owner, origin in (("s1", ns + "telegram:dm:1", name, {"profile": name, "chat": 1}),
                                        ("s2", other + "cli:x", "coder", {"profile": "coder"}),
                                        ("s3", None, name, None), ("s4", "agent:workshop:x", "workshop", None)):
            conn.execute("INSERT INTO sessions (id, source, session_key, profile_name, origin_json, started_at) "
                         "VALUES (?, 'telegram', ?, ?, ?, 1.0)", (sid, key, owner, origin and json.dumps(origin)))
        for key in (ns + "telegram:dm:1", ns + "slack:c:2", other + "x"):
            entry = {"session_key": key, "origin": {"profile": key.split(":")[1]}, "n": 1}
            conn.execute("INSERT INTO gateway_routing VALUES ('', ?, ?, 1.0)", (key, json.dumps(entry)))
        if collide:
            conn.execute("INSERT INTO gateway_routing VALUES ('', ?, '{}', 1.0)", (f"agent:{collide}:telegram:dm:1",))
        conn.execute("INSERT INTO gateway_routing VALUES ('s', ?, 'not json', 1.0)", (ns + "raw",))
        conn.executemany("INSERT INTO gateway_heartbeats VALUES (?, 1, 1.0, 1.0, ?, 'h')", [("b1", name), ("b2", "x")])
        reference = "profile-config-v1:" + json.dumps({"home": own, "profile": own, "fp": "f"}, sort_keys=True)
        meta = {"gateway.api.binding.v1.a": {"route": ns + "api:1", "entry": {"session_key": ns + "api:1"},
                                              "profile_id": own},
                "gateway.api.binding.v1.b": "[1]",
                "gateway.local_policy.v1:p": {"route": ns + "p", "policy": {"config_secret_ref": reference},
                                              "entry": {"origin": {"profile": name}}, "lineage": []}}
        for key, value in meta.items():
            conn.execute("INSERT INTO state_meta VALUES (?, ?)", (key, value if isinstance(value, str) else
                                                                  json.dumps(value)))
        if lazy:
            for ddl in TOPIC_DDL:
                conn.execute(ddl)
            conn.execute("INSERT INTO telegram_dm_topic_mode VALUES (?, '1', 'u', 1, 1.0, 1.0, 1, 1, 1.0, '', '')",
                         (name,))
            conn.execute("INSERT INTO telegram_dm_topic_bindings VALUES (?, '1', 't', 'u', ?, 's1', 'auto', 1.0, 1.0)",
                         (name, ns + "telegram:dm:1"))
            for oid, key, state, adapter in (("o1", ns + "telegram:dm:1", "pending", None),
                                             ("o2", other + "x", "pending", name),
                                             ("o3", ns + "y", "delivered", None), ("o4", other + "z", "pending", "c")):
                conn.execute("INSERT INTO delivery_obligations VALUES (?, ?, 'telegram', '1', NULL, 'hi', ?, 0, 1.0, "
                             "1.0, NULL, NULL, NULL, ?)", (oid, key, state, adapter))
        conn.close()

    return step


def checkpoints(profile: str, *workdirs: str):
    """A prepare step: main's checkpoint code takes one snapshot of each working directory (relative to the
    case) in *profile*'s store and records one write in it."""
    script = ("import sys\nfrom agent.checkpoints.manager import CheckpointManager\n"
              "m = CheckpointManager(enabled=True)\nfor wd in sys.argv[1:]:\n    m.new_turn()\n"
              "    assert m.ensure_checkpoint(wd, 'test')\n"
              "    m.record_agent_write(wd + '/a.txt')\n")

    def step(case: Path) -> None:
        from main_tree import venv

        dirs = [case / d for d in workdirs]
        for d in dirs:
            write(d / "a.txt", "a\n")
        extra = environment()
        env = dict(CAPTURE, HOME=str(case / "u"), HERMES_HOME=str(case / "h" / "profiles" / profile),
                   **{k: extra[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
        subprocess.run([str(venv() / "bin" / "python"), "-c", script, *map(str, dirs)], env=env, cwd=CHECKOUT,
                       check=True, capture_output=True, timeout=120)

    return step


def without_store_internals(out: tuple, entries: Tree) -> tuple[tuple, Tree]:
    """Main's store caches its column lists and makes a state.db owner-only whenever it opens one (the store's
    concern, not the verb's); a checkpoint project records the inode of its working directory's parent, which
    differs between the two copies of the case."""
    out, entries = without_main_internals(out, entries)
    kept = {}
    for key, value in entries.items():
        if re.fullmatch(r"h(/profiles/[^/]+)?/cache(/schema_columns\.json)?", key):
            continue
        if key.endswith("state.db"):
            value = (value[0], 0, value[2])
        if "/checkpoints/store/projects/" in key and value[0] == "file":
            value = (*value[:2], re.sub(rb'"workdir_parent_ino": \d+', b'"workdir_parent_ino": 0', value[2]))
        kept[key] = value
    return out, kept


IDENTITY = {
    "delete, the root's state.db": (home_where(home_with("work"), state_db(".", lazy=True)),
                                    ["profile", "delete", "work", "-y"]),
    "delete, the root's state.db without lazy tables": (home_where(home_with("work"), state_db(".")),
                                                        ["profile", "delete", "work", "-y"]),
    "delete, only checkpoints": (home_where(home_with("work"), checkpoints("work", "h/profiles/work/workspace/p")),
                                 ["profile", "delete", "work", "-y"]),
    "rename, both state.db files": (home_where(home_with("work"), state_db(".", lazy=True),
                                               state_db("profiles/work", lazy=True)),
                                    ["profile", "rename", "work", "job"]),
    "rename, only its own state.db": (home_where(home_with("work"), state_db("profiles/work")),
                                      ["profile", "rename", "work", "job"]),
    "rename onto routed identity": (home_where(home_with("work"), state_db(".", collide="job"),
                                               state_db("profiles/work", lazy=True)),
                                    ["profile", "rename", "work", "job"]),
    "rename, checkpoints inside and outside": (
        home_where(home_with("work"),
                   checkpoints("work", "h/profiles/work/workspace/p", "h/profiles/work/x/y", "w/ext")),
        ["profile", "rename", "work", "job"]),
    "rename, checkpoints of a folder that is gone": (
        home_where(home_with("work"), checkpoints("work", "h/profiles/work/workspace/p", "h/profiles/work/tmp"),
                   lambda c: (c / "h/profiles/work/tmp/a.txt").unlink(), lambda c: (c / "h/profiles/work/tmp").rmdir()),
        ["profile", "rename", "work", "job"]),
    "rename, checkpoints and state": (home_where(home_with("work"), state_db("profiles/work"),
                                                 checkpoints("work", "h/profiles/work/workspace/p")),
                                      ["profile", "rename", "work", "job"]),
}


@pytest.mark.parametrize("case", IDENTITY)
def test_profile_identity_settles_like_original(case: str, tmp_path: Path) -> None:
    prepare, argv = IDENTITY[case]
    both(tmp_path, prepare, argv, normalize=without_store_internals)


def test_profile_delete_leaves_its_own_state_db_alone(tmp_path: Path) -> None:
    """Deliberate difference: main also opens the deleted profile's own state.db to purge it, after it has
    tombstoned the directory, so the open always fails (`Named profile home does not exist`) and the delete
    ends with exit 1 and a `purge-identity` retry, though the file goes with the directory a moment later.
    New code settles the root's file only and exits 0. Everything else (stdout up to main's error, the root's
    rows, the files) is the same."""
    prepare = home_where(home_with("work"), state_db(".", lazy=True), state_db("profiles/work"))
    case = tmp_path / "case"
    for part in ("h", "u", "w"):
        (case / part).mkdir(parents=True)
    prepare(case)
    import shutil

    shutil.copytree(case, tmp_path / "pristine", symlinks=True)
    new = run_in(case, ["profile", "delete", "work", "-y"], True)
    new_tree = tree(case)
    reset(case, tmp_path / "pristine")
    old = run_in(case, ["profile", "delete", "work", "-y"], False)
    pending = ("Error: Profile 'work' was deleted, but its session/routing identity settlement is still pending — "
               "run: hermes profile purge-identity work\n")
    assert (new[0] + pending, new[1], new[2], old[2]) == (old[0], "", 0, 1)
    assert old[1].startswith("⚠ Profile was deleted, but identity purge failed for ") and "does not exist" in old[1]
    assert new_tree["h/state.db"][2] == tree(case)["h/state.db"][2]  # the rows (main also makes it owner-only)
    assert not (case / "h/profiles/work").exists() and "h/profiles/work" not in new_tree


def test_profile_rename_with_a_state_db_of_an_older_version_matches_original(tmp_path: Path) -> None:
    """The store upgrades an older `state.db` on open (core, round 2), so rename runs as main's does.
    The one log line naming the copy kept before the upgrade is an intended difference (REASONS,
    "`state.db` from an older `main`"): it is taken off stderr before the comparison."""
    import sqlite3

    outs = []
    for new in (True, False):
        case = tmp_path / ("new" if new else "old") / "case"
        for part in ("h", "u", "w"):
            (case / part).mkdir(parents=True)
        home_with("work")(case)
        conn = sqlite3.connect(case / "h/profiles/work/state.db")
        conn.executescript("CREATE TABLE schema_version (version INTEGER); INSERT INTO schema_version VALUES (30);")
        conn.close()
        out, err, code = run_in(case, ["profile", "rename", "work", "job"], new)
        err = "".join(line for line in err.splitlines(keepends=True) if not line.startswith("Upgraded state.db"))
        outs.append((out.replace(str(case), "$CASE"), err, code))
    assert outs[0] == outs[1]


# --- export and import: their cases go below this line -------------------------------------------------


def archive_of(path: Path, entries: list[tuple]) -> None:
    """A .tar.gz with *entries*: (name, kind, payload, mode); kind is file, dir, sym, hard or fifo."""
    import io
    import tarfile

    path.parent.mkdir(parents=True, exist_ok=True)
    kinds = {"file": tarfile.REGTYPE, "dir": tarfile.DIRTYPE, "sym": tarfile.SYMTYPE, "hard": tarfile.LNKTYPE,
             "fifo": tarfile.FIFOTYPE}
    with tarfile.open(path, "w:gz") as archive:
        for name, kind, payload, mode in entries:
            info = tarfile.TarInfo(name)
            info.type, info.mode = kinds[kind], mode
            if kind == "file":
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            else:
                info.linkname = payload
                archive.addfile(info)


def archive_in_w(name: str, entries: list[tuple]):
    return lambda case: archive_of(case / "w" / name, entries)


def files(base: str, spec: dict[str, str | bytes]):
    """A prepare step writing *spec* (relative path -> content; content `->x` makes a link to x)."""

    def step(case: Path) -> None:
        for relative, content in spec.items():
            path = case / base / relative
            if isinstance(content, str) and content.startswith("->"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.unlink(missing_ok=True)
                path.symlink_to(content[2:].replace("<case>", str(case)))
            else:
                write(path, content)

    return step


def fifo(relative: str):
    return lambda case: os.mkfifo(case / relative)


def skeleton(case: Path) -> None:
    """The dirs main's startup makes in the root, already there (so the archive of the root agrees)."""
    for name in ("cron", "memories", "sessions", "skills"):
        (case / "h" / name).mkdir(exist_ok=True)
        (case / "h" / name).chmod(0o700)
    (case / "h").chmod(0o700)


# A named profile holding every kind of entry an export leaves out, and the ones it keeps.
EXCLUDED = {
    ".env": "OPENAI_API_KEY=sk-x\n", "auth.json": "{}", "auth.json.bak": "{}", ".env.bak2": "A=1\n",
    "config.yaml.bak.1": "model: old\n", "config.yaml.note": "password: hunter2hunter2\n",
    "mcp-tokens/t.json": "{}", "Platforms/Pairing/p.json": "{}", "platforms/other.json": "{}",
    "home/.gitconfig": "[user]\n", "cache/x": "c", "installs/x": "i", "tools/x": "t",
    "skills/s/SKILL.md": "s\n", "skills/s/.ssh/id": "k", "skills/s/.config/gh/hosts.yml": "g\n",
    "skills/s/.config/other.yml": "o\n", "skills/s/auth.json": "{}", "skills/s/.env": "B=2\n",
    "skills/s/__pycache__/m.pyc": b"\0", "skills/s/m.pyc": b"\0", "skills/s/run.sock": "", "skills/s/w.tmp": "",
    "logs/agent.log": "line\n", "state.db": b"SQLite", "sessions/s.json": "{}", "memories/MEMORY.md": "m\n",
    "bws_cache.json": "{}", "gateway-connections.json.1": "{}", "webapp/x": "w", "package.json": "{}",
    "link-in": "->SOUL.md", "link-abs-in": "-><case>/h/profiles/work/memories/MEMORY.md",
    "link-out": "->/etc/hostname", "link-dangling": "->nowhere",
}
DEFAULT_EXCLUDED = {
    ".env": "A=1\n", "auth.json": "{}", "state.db": b"SQLite", "logs/a.log": "l\n", "random-dir/f": "f\n",
    "notes.txt": "n\n", "package.json": "{}", "todo.json": "[]", "cache/x": "c", "skills/s/SKILL.md": "s\n",
    "skills/s/package.json": "{}", "skills/s/package-lock.json": "{}", "skills/s/.env": "B=1\n",
    "skills/s/.ssh/id": "k", "memories/USER.md": "u\n", "plugins/p/plugin.yaml": "name: p\n",
    "mcp-tokens/t.json": "{}", "scripts/run.sh": "echo\n", "profiles/coder/config.yaml": "model: c\n",
}
# Secrets every scrub masks the same way in both trees.
SECRETS = {
    "config.yaml": "model: m\npassword: hunter2hunter2\nkeys:\n  OPENAI_API_KEY: plain-value-123456\n",
    "skills/s/notes.md": "export OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz123456\ncall +14155552671\n",
    "skills/s/vault.json": '{"a": {"encoding": "plain", "value": "s3cret"}, "b": [{"encoding": "x", "value": ""}]}',
    "skills/s/plain.json": '{"a": 1}', "skills/s/.env.example": "TOKEN=abcdefghijklmnop\n",
    ".cursorrules": "GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n",
    "skills/s/crlf.txt": "password: hunter2hunter2\r\nok\r\n", "skills/s/clean.txt": "nothing\r\n",
    "skills/s/bin.dat": "password: hunter2hunter2\n", "skills/s/latin.txt": b"password: \xff\xfe\n",
    "skills/s/linked.md": "->../../SOUL.md", "SOUL.md": "my token is sk-abcdefghijklmnopqrstuvwxyz123456\n",
}


def unstamped_temp(out: tuple, entries: Tree) -> tuple[tuple, Tree]:
    """The random name of the temp file an export writes before renaming it into place."""
    return tuple(re.sub(r"\.archive_\w{8}\.", ".archive_<rand>.", s) if isinstance(s, str) else s
                 for s in out), entries


EXPORT = {
    "a named profile to the managed folder": (home_with("work"), ["profile", "export", "work"]),
    "a named profile with -o": (home_with("work"), ["profile", "export", "work", "-o", "out.tgz"]),
    "-o naming .tar.gz in a subfolder": (home_where(home_with("work"), lambda c: (c / "w/sub").mkdir()),
                                         ["profile", "export", "work", "-o", "./sub/x.tar.gz"]),
    "-o into a missing folder": (home_with("work"), ["profile", "export", "work", "-o", "nope/x.tgz"]),
    "-o over an existing file": (home_where(home_with("work"),
                                            archive_in_w("out.tar.gz", [("x/a", "file", b"a", 0o644)])),
                                 ["profile", "export", "work", "-o", "out.tar.gz"]),
    "typed in capitals": (home_with("work"), ["profile", "export", " Work "]),
    "default to the managed folder": (home_where(home_with(), skeleton), ["profile", "export", "default"]),
    "DEFAULT with -o": (home_where(home_with(), skeleton), ["profile", "export", "DEFAULT", "-o", "d.tgz"]),
    "from inside a profile": (home_with("work", "coder"), ["-p", "coder", "profile", "export", "work"]),
    "missing": (home_with("work"), ["profile", "export", "nope"]),
    "missing, with -o": (home_with("work"), ["profile", "export", "nope", "-o", "x.tgz"]),
    "invalid": (home_with(), ["profile", "export", "Bad Name!"]),
    "blank": (home_with(), ["profile", "export", "  "]),
    "reserved": (home_with(), ["profile", "export", "hermes"]),
    "half deleted": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n")),
                     ["profile", "export", "work"]),
    "deleted": (home_where(home_with(), lambda c: tomb(c, "work", b"deleted\n")), ["profile", "export", "work"]),
    "a shell with no identity": (home_where(home_with(), files("h/profiles/ghost", {"notes.txt": "n\n"})),
                                 ["profile", "export", "ghost", "-o", "g.tgz"]),
    "what a named export leaves out": (home_where(home_with("work"), files("h/profiles/work", EXCLUDED)),
                                       ["profile", "export", "work", "-o", "out.tgz"]),
    "what a default export leaves out": (home_where(home_with("work"), skeleton, files("h", DEFAULT_EXCLUDED)),
                                         ["profile", "export", "default", "-o", "out.tgz"]),
    "secrets masked in a named export": (home_where(home_with("work"), files("h/profiles/work", SECRETS)),
                                         ["profile", "export", "work", "-o", "out.tgz"]),
    "secrets masked in a default export": (home_where(home_with(), skeleton, files("h", SECRETS)),
                                           ["profile", "export", "default", "-o", "out.tgz"]),
    "the root inside a Git checkout": (home_where(home_with("work"), lambda c: (c / "h" / ".git").mkdir()),
                                       ["profile", "export", "work"]),
    "the managed folder is a link": (home_where(home_with("work"), lambda c: (c / "w" / "elsewhere").mkdir(),
                                                files("h", {"profile-exports": "-><case>/w/elsewhere"})),
                                     ["profile", "export", "work"]),
}


@pytest.mark.parametrize("case", EXPORT)
def test_profile_export_matches_original(case: str, tmp_path: Path) -> None:
    prepare, argv = EXPORT[case]
    both(tmp_path, prepare, argv, normalize=unstamped_temp)


def test_profile_export_skips_a_fifo(tmp_path: Path) -> None:
    """A FIFO (which no copy can take, so `both` cannot snapshot it) is left out of the archive, and the export
    goes on. Each tree runs on its own freshly built case at the same path."""
    import shutil

    prepare = home_where(home_with("work"), files("h/profiles/work", {"skills/s/SKILL.md": "s\n"}),
                         fifo("h/profiles/work/skills/s/pipe"), fifo("h/profiles/work/pipe"))
    seen = []
    for new in (True, False):
        case = tmp_path / "case"
        shutil.rmtree(case, ignore_errors=True)
        for part in ("h", "u", "w"):
            (case / part).mkdir(parents=True)
        prepare(case)
        out = run_in(case, ["profile", "export", "work", "-o", "out.tgz"], new)
        seen.append((out, members((case / "w" / "out.tar.gz").read_bytes())))
    assert seen[0] == seen[1]
    assert seen[0][0][2] == 0


def test_profile_export_masks_a_vendor_key_under_a_secret_field(tmp_path: Path) -> None:
    prepare = home_where(home_with("work"), files("h/profiles/work", {
        "config.yaml": "model: m\napi_key: sk-proj-abcdefghijklmnopqrstuvwx1234\n",
        "notes.md": "Bearer sk-proj-abcdefghijklmnopqrstuvwx1234\n"}))
    both(tmp_path, prepare, ["profile", "export", "work", "-o", "out.tgz"])


def exported(name: str = "work", extra: list[tuple] | None = None) -> list[tuple]:
    """Members shaped like an export of *name*: modes to settle, a managed runtime, links inside."""
    return [(f"{name}/", "dir", "", 0o755), (f"{name}/config.yaml", "file", b"model: m\n", 0o666),
            (f"{name}/.env", "file", b"A=1\n", 0o644), (f"{name}/SOUL.md", "file", b"soul\n", 0o640),
            (f"{name}/skills/s/SKILL.md", "file", b"s\n", 0o600), (f"{name}/installs/x", "file", b"i", 0o644),
            (f"{name}/cache", "file", b"c", 0o644), (f"{name}/tools/", "dir", "", 0o755),
            (f"{name}/soul-link", "sym", "SOUL.md", 0o777), (f"{name}/skills/up", "sym", "../SOUL.md", 0o777),
            *(extra or [])]


IMPORT = {
    "an export": (home_where(home_with(), archive_in_w("w.tgz", exported())), ["profile", "import", "w.tgz"]),
    "with --name": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                    ["profile", "import", "w.tgz", "--name", "Mine"]),
    "a root in capitals": (home_where(home_with(), archive_in_w("w.tgz", exported("Work"))),
                           ["profile", "import", "w.tgz"]),
    "members with no directory entries": (home_where(home_with(), archive_in_w("w.tgz", [
        ("./p/a", "file", b"a", 0o777), ("p/d/b", "file", b"b", 0o600)])), ["profile", "import", "w.tgz"]),
    "a .env that is a link": (home_where(home_with(), archive_in_w("w.tgz", [
        ("p/real", "file", b"A=1\n", 0o644), ("p/.env", "sym", "real", 0o777)])), ["profile", "import", "w.tgz"]),
    "name taken": (home_where(home_with("work"), archive_in_w("w.tgz", exported())), ["profile", "import", "w.tgz"]),
    "name half deleted": (home_where(home_with("work"), lambda c: tomb(c, "work", b"incomplete\n"),
                                     archive_in_w("w.tgz", exported())), ["profile", "import", "w.tgz"]),
    "a deleted name": (home_where(home_with(), lambda c: tomb(c, "work", b"deleted\n"),
                                  archive_in_w("w.tgz", exported())), ["profile", "import", "w.tgz"]),
    "a deleted name's empty shell": (home_where(home_with(), lambda c: tomb(c, "work", b"deleted\n"),
                                                lambda c: (c / "h/profiles/work").mkdir(parents=True),
                                                archive_in_w("w.tgz", exported())), ["profile", "import", "w.tgz"]),
    "a shell with no identity": (home_where(home_with(), files("h/profiles/work", {"notes.txt": "n"}),
                                            archive_in_w("w.tgz", exported())), ["profile", "import", "w.tgz"]),
    "a default archive": (home_where(home_with(), archive_in_w("d.tgz", exported("default"))),
                          ["profile", "import", "d.tgz"]),
    "--name default": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                       ["profile", "import", "w.tgz", "--name", "Default"]),
    "--name reserved": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                        ["profile", "import", "w.tgz", "--name", "sudo"]),
    "--name invalid": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                       ["profile", "import", "w.tgz", "--name", "my work"]),
    "--name blank": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                     ["profile", "import", "w.tgz", "--name", " "]),
    "an invalid root": (home_where(home_with(), archive_in_w("w.tgz", [("bad name/a", "file", b"a", 0o644)])),
                        ["profile", "import", "w.tgz"]),
    "missing archive": (home_with(), ["profile", "import", "./nope.tar.gz"]),
    "a path that escapes": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/../../evil", "file", b"x", 0o644)]))), ["profile", "import", "w.tgz"]),
    "an absolute path": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("/tmp/evil", "file", b"x", 0o644)]))), ["profile", "import", "w.tgz", "--name", "x"]),
    "a Windows drive path": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("C:\\evil", "file", b"x", 0o644)]))), ["profile", "import", "w.tgz"]),
    "a hard link": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/h", "hard", "work/SOUL.md", 0o644)]))), ["profile", "import", "w.tgz"]),
    "a FIFO": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[("work/f", "fifo", "", 0o644)]))),
               ["profile", "import", "w.tgz"]),
    "a symlink out of the tree": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/s", "sym", "../../config.yaml", 0o777)]))), ["profile", "import", "w.tgz"]),
    "an absolute symlink": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/s", "sym", "/etc/hostname", 0o777)]))), ["profile", "import", "w.tgz"]),
    "a symlink back in by the root's name": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/s", "sym", "../work/SOUL.md", 0o777)]))), ["profile", "import", "w.tgz", "--name", "other"]),
    "a symlink through a symlink": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/d", "sym", "skills", 0o777), ("work/d/x", "sym", "s", 0o777)]))), ["profile", "import", "w.tgz"]),
    "two symlinks at one name": (home_where(home_with(), archive_in_w("w.tgz", exported(extra=[
        ("work/s", "sym", "SOUL.md", 0o777), ("work/s", "sym", "config.yaml", 0o777)]))),
        ["profile", "import", "w.tgz"]),
    "two top folders": (home_where(home_with(), archive_in_w("w.tgz", [("a/x", "file", b"", 0o644),
                                                                       ("b/y", "file", b"", 0o644)])),
                        ["profile", "import", "w.tgz"]),
    "two top folders with --name": (home_where(home_with(), archive_in_w("w.tgz", [("a/x", "file", b"", 0o644),
                                                                                   ("b/y", "file", b"", 0o644)])),
                                    ["profile", "import", "w.tgz", "--name", "work"]),
    "only loose files, with --name": (home_where(home_with(), archive_in_w("w.tgz", [("x", "file", b"", 0o644)])),
                                      ["profile", "import", "w.tgz", "--name", "work"]),
    "an empty archive": (home_where(home_with(), archive_in_w("w.tgz", [])), ["profile", "import", "w.tgz"]),
    "alias shadows a subcommand": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                                   ["profile", "import", "w.tgz", "--name", "chat"]),
    "alias shadows a system command": (home_where(home_with(), archive_in_w("w.tgz", exported())),
                                       ["profile", "import", "w.tgz", "--name", "ls"]),
    "from inside a profile": (home_where(home_with("coder"), archive_in_w("w.tgz", exported())),
                              ["-p", "coder", "profile", "import", "w.tgz"]),
}


@pytest.mark.parametrize("case", IMPORT)
def test_profile_import_matches_original(case: str, tmp_path: Path) -> None:
    prepare, argv = IMPORT[case]
    both(tmp_path, prepare, argv)


def test_profile_import_wrapper_names_the_hermes_on_path(tmp_path: Path) -> None:
    """The wrapper an import writes runs the `hermes` PATH finds."""
    case = tmp_path / "case"
    path = f"{case / 'w' / 'bin'}:/usr/bin:/bin"

    def prepare(case: Path) -> None:
        home_with()(case)
        archive_of(case / "w" / "w.tgz", exported())
        write(case / "w" / "bin" / "hermes", "#!/bin/sh\n")
        (case / "w" / "bin" / "hermes").chmod(0o755)

    both(tmp_path, prepare, ["profile", "import", "w.tgz"], env={"PATH": path})


def test_profile_round_trip_matches_original(tmp_path: Path) -> None:
    """What one tree exports, the other imports to the same files."""
    kept = {k: v for k, v in {**EXCLUDED, **SECRETS}.items() if k != "link-out"}  # import refuses absolute links
    prepare = home_where(home_with("work"), files("h/profiles/work", kept))
    case = tmp_path / "case"
    for part in ("h", "u", "w"):
        (case / part).mkdir(parents=True)
    prepare(case)
    assert run_in(case, ["profile", "export", "work", "-o", "a.tgz"], True)[2] == 0
    archive = (case / "w" / "a.tar.gz").read_bytes()

    def again(case: Path) -> None:
        home_with()(case)
        write(case / "w" / "a.tar.gz", archive)

    (tmp_path / "again").mkdir()
    # Main creates an invalid YAML alias when it scrubs a password. Pin the exact one-line
    # repair on import and compare everything else (permissions, remaining bytes and files).
    passwords = []

    def compare(out: tuple, entries: Tree) -> tuple[tuple, Tree]:
        key = "h/profiles/copy/config.yaml"
        kind, mode, content = entries[key]
        lines = content.splitlines(keepends=True)
        passwords.append(lines.pop(1))
        return out, {**entries, key: (kind, mode, b"".join(lines))}

    both(tmp_path / "again", again, ["profile", "import", "a.tar.gz", "--name", "copy"], normalize=compare)
    assert passwords == [b"password: ''\n", b"password: ***\n"]


def test_profile_import_of_a_file_that_is_not_an_archive(tmp_path: Path) -> None:
    """Deliberate difference: main dies with a `tarfile.ReadError` traceback on stderr; new code says why in
    one line, as for every other refusal. Both exit 1 and write nothing."""
    case = tmp_path / "case"
    for part in ("h", "u", "w"):
        (case / part).mkdir(parents=True)
    home_with()(case)
    write(case / "w" / "junk.tgz", "not an archive\n")
    before = tree(case)
    assert run_in(case, ["profile", "import", "junk.tgz"], True) == ("Error: not a gzip file\n", "", 1)
    assert tree(case) == before
    _, err, code = run_in(case, ["profile", "import", "junk.tgz"], False)
    assert (code, "tarfile.ReadError: not a gzip file" in err) == (1, True)
    assert not (case / "h" / "profiles").exists()


# --- clones ----------------------------------------------------------------------------------------------
#
# A source home with everything a clone takes, edits or leaves behind: config with platform sections and the
# multiplexer's flags, keys and bot lines, skills with caches, memories, history, runtime records, bot state.

SOURCE = {
    "config.yaml": "# mine\nmodel:\n  default: x   # pinned\n  provider: openai\nagent:\n  max_turns: 7\n"
                   "platforms:\n  telegram:\n    enabled: true\ndiscord:\n  token: d\n"
                   "gateway:\n  multiplex_profiles: true\n  platforms:\n    slack: {}\nupdate:\n  installs: [a]\n",
    ".env": "OPENAI_API_KEY=sk-1\nTELEGRAM_BOT_TOKEN=1:a\nEMAIL_PASSWORD=p\nGATEWAY_ALLOW_ALL_USERS=true\n# c\n",
    "SOUL.md": "source soul\n", "skills/a/one/SKILL.md": "s\n", "skills/a/one/__pycache__/m.pyc": b"\0",
    "skills/a/one/x.tmp": "t", "skills/link": "->a", "memories/MEMORY.md": "m\n", "memories/USER.md": "u\n",
    "memories/notes.md": "n\n", "sessions/x.json": "{}", "logs/agent.log": "l\n", "cron/jobs.json": "[]",
    "pairing/p.json": "{}", "telegram_state.json": "{}", "platforms/x": "x", "gateway.pid": "1",
    "processes.json": "{}", "notes.txt": "keep\n", "import-sync.json": "{}", "checkpoints/x": "c",
    "gateway-connections.json": "{}", "runtime/provider-plugins/p": "p", "runtime/keep": "k",
    "bot-desktop/env": "e", "bot-desktop/keep": "k", "hermes-agent/x": "repo", "node/x": "n",
}
PLAIN_SOURCE = {"config.yaml": "model: gpt-4o\n", ".env": "OPENAI_API_KEY=sk-1\n", "SOUL.md": "s\n"}


def modes(spec: dict[str, int]):
    def step(case: Path) -> None:
        for relative, mode in spec.items():
            (case / relative).chmod(mode)

    return step


CLONE = {
    "--clone-from inheriting the launch model": (
        home_where(home_with("coder", root_config="model:\n  default: m\n  provider: openai\n"),
                   files("h/profiles/coder", {"config.yaml": "agent: {}\n"})),
        ["profile", "create", "work", "--clone-from", "coder"]),
    "--clone-from inheriting the selected named endpoint": (
        home_where(home_with("coder", root_config="model:\n  provider: custom:lab\n  default: m\nproviders:\n"
                              "  lab:\n    api: http://127.0.0.1:12345/v1\n    api_key: ${TOKEN}\n"),
                   files("h/profiles/coder", {"config.yaml": "agent: {}\n"})),
        ["profile", "create", "work", "--clone-from", "coder"]),
    "--clone-from inheriting an aggregator model without the old key pointer": (
        home_where(home_with("coder", root_config="model:\n  provider: openrouter\n  default: claude-sonnet-4.6\n"),
                   files("h/profiles/coder", {"config.yaml":
                         "model: {provider: openrouter, temperature: 0.3, key_env: API_KEY}\n"})),
        ["profile", "create", "work", "--clone-from", "coder"]),
    "--clone with --isolated-auth and logins": (home_where(home_with(), files("h", {"auth.json": "{}"})),
                                                ["profile", "create", "work", "--clone", "--isolated-auth"]),
    "--clone of a profile's own logins": (
        home_where(home_with("coder"), files("h/profiles/coder", {"auth.json": "{}"})),
        ["profile", "create", "work", "--clone-from", "coder"]),
    "--clone-from inheriting a custom voice and preserving the source stt": (
        home_where(home_with("coder", root_config="tts:\n  provider: gemini\nstt:\n  provider: openai\n"),
                   files("h/profiles/coder", {"config.yaml": "stt:\n  provider: groq\n"})),
        ["profile", "create", "work", "--clone-from", "coder", "--no-alias"]),
    "--clone-from inheriting launch voice settings": (
        home_where(home_with("coder", root_config="tts:\n  provider: edge\n")),
        ["profile", "create", "work", "--clone-from", "coder"]),
    "--clone of a .env naming another variable": (home_where(home_with(), env_file("A=${B}\n")),
                                                  ["profile", "create", "work", "--clone"]),
    "--clone of a memory provider": (home_with(root_config="memory:\n  provider: honcho\n"),
                                     ["profile", "create", "work", "--clone"]),

    "--clone carries only the selected memory provider": (
        home_where(home_with(root_config="memory:\n  provider: hindsight\n"),
                   files("h", {"hindsight/config.json": '{"bank_id":"demo"}', "mem0.json": '{"inactive":true}'}),
                   modes({"h/hindsight": 0o700, "h/hindsight/config.json": 0o644})),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone keeps an active flat memory config private": (
        home_where(home_with(root_config="memory:\n  provider: honcho\n"),
                   files("h", {"honcho.json": '{"account":"local"}', "mem0.json": '{"inactive":true}'})),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone of plugins": (home_where(home_with(), files("h", {"plugins/p/plugin.yaml": "name: p\n"})),
                           ["profile", "create", "work", "--clone"]),
    "--clone-from carries plugin revision without pending installer directories": (
        home_where(home_with("lab"), files("h/profiles/lab/plugins", {
            "second/plugin.yaml": "name: second\n", "first/plugin.yaml": "name: first\n",
            ".install-metadata.json": '{"first":{"pinned":true,"revision":"offline"}}',
            ".update-old/old": "old", ".install-next/tree": "next", "first/__pycache__/x": "cache",
            "second/.install-nested/keep": "user file", "first/ignored.tmp": "tmp",
        })), ["profile", "create", "work", "--clone-from", "lab", "--no-alias"]),
    "--clone of the launch profile": (home_where(home_with(), files("h", SOURCE)),
                                      ["profile", "create", "work", "--clone"]),
    "--clone-all of the launch profile": (home_where(home_with(), files("h", SOURCE)),
                                          ["profile", "create", "work", "--clone-all"]),
    "--clone keeping channels": (home_where(home_with(), files("h", SOURCE)),
                                 ["profile", "create", "work", "--clone", "--clone-channels", "--no-alias"]),
    "--clone-all keeping channels": (home_where(home_with(), files("h", SOURCE)),
                                     ["profile", "create", "work", "--clone-all", "--clone-channels", "--no-alias"]),
    "--clone-from a named profile": (home_where(home_with("coder"), files("h/profiles/coder", SOURCE)),
                                     ["profile", "create", "work", "--clone-from", " Coder ", "--no-alias"]),
    "--clone-all from a named profile": (home_where(home_with("coder"), files("h/profiles/coder", SOURCE)),
                                         ["profile", "create", "work", "--clone-all", "--clone-from", "coder"]),
    "--clone-from default inside a profile": (home_where(home_with("coder"), files("h", PLAIN_SOURCE)),
                                              ["-p", "coder", "profile", "create", "work", "--clone-from", "default"]),
    "--clone inside a profile": (home_where(home_with("coder"), files("h/profiles/coder", PLAIN_SOURCE)),
                                 ["-p", "coder", "profile", "create", "work", "--clone", "--no-alias"]),
    "--clone-from a missing profile": (home_with(), ["profile", "create", "work", "--clone-from", "nope"]),
    "--clone-from an invalid name": (home_with(), ["profile", "create", "work", "--clone-from", "a b"]),
    "--clone onto a taken name": (home_with("work"), ["profile", "create", "work", "--clone-from", "nope"]),
    "--clone with only bot keys": (home_where(home_with(), files("h", {".env": "TELEGRAM_BOT_TOKEN=1\n"})),
                                   ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone-from a profile with only bot keys": (
        home_where(home_with("coder"), env_file("A=1\nSLACK_BOT_TOKEN=x\n"),
                   files("h/profiles/coder", {".env": "DISCORD_BOT_TOKEN=1\n"})),
        ["profile", "create", "work", "--clone-from", "coder", "--no-alias"]),
    "--clone with sync imports and a description": (
        home_where(home_with(), files("h", SOURCE)),
        ["profile", "create", "work", "--clone", "--sync-imports", "--description", "A clone.", "--no-alias"]),
    "--clone of an unstamped config, loose modes": (
        home_where(home_with(root_config="agent:\n  max_turns: 3\n"), files("h", {".env": "A=1\n"}),
                   modes({"h/config.yaml": 0o666, "h/.env": 0o644})),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone-all, loose modes": (home_where(home_with(), files("h", {".env": "A=1\n", "skills/s/SKILL.md": "s"}),
                                            modes({"h/config.yaml": 0o666, "h/.env": 0o644, "h/skills": 0o775})),
                                 ["profile", "create", "work", "--clone-all", "--no-alias"]),
    "--clone of a zero-byte config": (home_with(root_config=""), ["profile", "create", "work", "--clone"]),
    "--clone-all of an empty mapping": (home_with(root_config="{}\n"), ["profile", "create", "work", "--clone-all"]),
    "--clone leaves an empty mapping after dropping multiplex":
        (home_with(root_config="gateway:\n  multiplex_profiles: true\n"), ["profile", "create", "work", "--clone"]),
    "--clone of an empty mapping": (home_with(root_config="{}\n"), ["profile", "create", "work", "--clone"]),
    "--clone of a comment-only config": (home_with(root_config="# blank\n"), ["profile", "create", "work", "--clone"]),
    "--clone of a home with no config": (lambda case: write(case / "h" / ".env", "A=1\n"),
                                         ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone, email run as a channel": (
        home_where(home_with(), files("h", {".env": "EMAIL_ADDRESS=a\nEMAIL_IMAP_HOST=i\nEMAIL_PASSWORD=p\n"
                                                    "EMAIL_SMTP_HOST=s\nTWILIO_AUTH_TOKEN=t\nHASS_TOKEN=h\n"})),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone, symlinked files": (home_where(home_with(), files("w", {"real.env": "A=1\nSLACK_BOT_TOKEN=s\n"}),
                                            files("h", {".env": "-><case>/w/real.env"})),
                                 ["profile", "create", "work", "--clone-all", "--no-alias"]),
    "--clone of a current config, loose mode": (
        home_where(home_with(root_config="model: m\n_config_version: 57\n"), modes({"h/config.yaml": 0o666})),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone of a config holding only channels": (
        home_with(root_config="platforms:\n  telegram: {}\n_config_version: 57\n"),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone-all of a config holding only channels": (
        home_with(root_config="\ufeff# top\r\nslack:\r\n  x: 1\r\nupdate:\r\n  installs: [a]\r\n  channel: beta\r\n"),
        ["profile", "create", "work", "--clone-all", "--no-alias"]),
    "--clone of a commented config": (
        home_with(root_config="# head\n\nmodel:  # the model\n  default: m\n\n# before\ngateway:\n"
                              "  multiplex_profiles: true   # mine\n  port: 9\nprofile_routes:\n  - a\n"),
        ["profile", "create", "work", "--clone", "--no-alias"]),
    "--clone-all of a named profile with links": (
        home_where(home_with("coder"), files("w", {"cfg.yaml": "model: c\nplatforms: {}\n", "soul": "linked\n"}),
                   files("h/profiles/coder", {"config.yaml": "-><case>/w/cfg.yaml", "SOUL.md": "->../../../w/soul",
                                              "skills/s/SKILL.md": "s\n", "plugins/p/plugin.yaml": "name: p\n",
                                              "whatsapp/session": "x", "slack_tokens.json": "{}"})),
        ["profile", "create", "work", "--clone-all", "--clone-from", "coder", "--no-alias"]),
    "--clone-from a deleted name": (home_where(home_with(), lambda c: tomb(c, "coder", b"deleted\n")),
                                    ["profile", "create", "work", "--clone-from", "coder"]),
    "--clone-from a half-deleted profile": (home_where(home_with("coder"), lambda c: tomb(c, "coder", b"incomplete\n")),
                                            ["profile", "create", "work", "--clone-from", "coder", "--no-alias"]),
}


@pytest.mark.parametrize("case", CLONE)
def test_profile_clone_matches_original(case: str, tmp_path: Path) -> None:
    """Main also sets up the source home it reads (skeleton folders, the home's mode, a config backup) when it
    is not the launch home; new code leaves the source as it was (an intended difference)."""
    prepare, argv = CLONE[case]
    named = argv[argv.index("--clone-from") + 1].strip().lower() if "--clone-from" in argv else None
    launch = argv[argv.index("-p") + 1] if "-p" in argv else "default"
    source = named or launch
    where = "h" if source == "default" else f"h/profiles/{source}"
    out, entries = both(tmp_path, prepare, argv, normalize=without_main_internals, copies=(where, "h/profiles/work"))
    if case == "--clone of a .env naming another variable":
        assert out[2] == 0
        assert entries["h/profiles/work/.env"][2] == b"A=${B}\n"


def test_profile_clone_all_of_logins_matches_original_except_for_private_mode(tmp_path: Path) -> None:
    """Main's copytree carries a loose source mode into the clone. The credential writer
    in this build publishes owner-only, even when no grants need filtering."""
    def prepare(case: Path) -> None:
        home_where(home_with(), files("h", {"auth.json": "{}"}))(case)
        (case / "h" / "auth.json").chmod(0o664)

    modes: list[int] = []

    def checked(out: tuple, entries: Tree) -> tuple[tuple, Tree]:
        output, kept = without_main_internals(out, entries)
        key = "h/profiles/work/auth.json"
        if os.name == "posix":
            expected = 0o600 if not modes else 0o664  # both() compares new, then main
            assert kept[key] == ("file", expected, b"{}")
            modes.append(expected)
            kept[key] = ("file", 0o600, b"{}")
        return output, kept

    both(tmp_path, prepare, ["profile", "create", "work", "--clone-all"], normalize=checked,
         copies=("h", "h/profiles/work"))
    if os.name == "posix":
        assert modes == [0o600, 0o664]


CLONE_NOT_BUILT = {  # each says so on stderr, exits 69 and writes nothing
    "--clone-all of a vault": (home_where(home_with(), files("h", {"vault/x": "v"})),
                               ["profile", "create", "work", "--clone-all"]),

}


@pytest.mark.parametrize("name", CLONE_NOT_BUILT)
def test_clone_forms_not_built_say_so_and_write_nothing(name: str, tmp_path: Path) -> None:
    prepare, argv = CLONE_NOT_BUILT[name]
    case = tmp_path / "case"
    for part in ("h", "u", "w"):
        (case / part).mkdir(parents=True)
    prepare(case)
    before = tree(case)
    _, err, code = run_in(case, argv, True)
    assert (code, "not in this build" in err) == (69, True)
    assert tree(case) == before


@pytest.mark.parametrize(("launch", "peer", "shared"), [
    ("default", "T=1:a\nTELEGRAM_BOT_TOKEN=${T}\n", True),
    ("default", "TELEGRAM_BOT_TOKEN=${MY_LOCAL_TOKEN}\n", False),
    ("work", "TELEGRAM_BOT_TOKEN=${MY_LOCAL_TOKEN}\n", True),
    ("default", 'TELEGRAM_BOT_TOKEN="${UNSET:-1:a}"\n', True),
    ("default", "T=1:a\nT\nTELEGRAM_BOT_TOKEN=${T}\nT=other\n", True),
    ("default", "TELEGRAM_BOT_TOKEN=${HERMES_TELEGRAM_TUNING}\n", True),
])
def test_shared_channel_warnings_resolve_references_in_each_profile(
        tmp_path: Path, launch: str, peer: str, shared: bool) -> None:
    write(tmp_path / "h/.env", "TELEGRAM_BOT_TOKEN=1:a\n")
    write(tmp_path / "h/profiles/work/.env", peer)
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(tmp_path / "h"),
               MY_LOCAL_TOKEN="1:a", HERMES_TELEGRAM_TUNING="1:a")
    argv = ([] if launch == "default" else ["-p", launch]) + ["profile", "list"]
    before = snapshot(tmp_path)
    new = run(argv, env, new=True)
    assert snapshot(tmp_path) == before
    restore(tmp_path, before)
    assert new == run(argv, env, new=False)
    output, error, status = new
    assert status == 0 and ("shares its telegram credential" in output) is shared
    assert "1:a" not in output + error


@pytest.mark.parametrize(("keep", "source", "running"), [
    (False, "HASS_TOKEN=${PRIVATE_TOKEN}\n", False),
    (False, "T=synthetic\nHASS_TOKEN=${T}\n", True),
    (True, "T=synthetic\nTELEGRAM_BOT_TOKEN=${T}\n", True),
])
def test_clone_resolves_channel_activity_without_expanding_copied_files(
        tmp_path: Path, keep: bool, source: str, running: bool) -> None:
    raw = "EXTRA=${HOME}\n" + source
    prepare = home_where(home_with("lab"), env_file(raw, "h/profiles/lab"))
    argv = ["profile", "create", "work", "--clone-from", "lab", "--no-alias"]
    if keep:
        argv.append("--clone-channels")
    out, changes = both(tmp_path, prepare, argv, env={"PRIVATE_TOKEN": "parent"},
                        normalize=without_main_internals, copies=("h/profiles/lab", "h/profiles/work"))
    assert out[2] == 0 and "synthetic" not in out[0] + out[1]
    copied = changes["h/profiles/work/.env"][2]
    expected = raw if keep or not running else raw.replace("HASS_TOKEN=${T}\n", "")
    assert copied == expected.encode()


@pytest.mark.parametrize(("marked", "source", "expected"), [
    ("work", True, b"OPENAI_API_KEY=cloned\n"),
    ("work", False, b"OPENAI_API_KEY=launch\n"),
    ("coder", True, b"OPENAI_API_KEY=cloned\n"),
    ("default", False, None),
    ("default", True, b"OPENAI_API_KEY=cloned\n"),
    ("other", False, b"OPENAI_API_KEY=launch\n"),
])
def test_create_respects_marked_home_keys(tmp_path: Path, marked: str, source: bool, expected: bytes | None) -> None:
    prepare = home_where(home_with("coder"), files("h", {
        ".env": "OPENAI_API_KEY=launch\n", "profiles/coder/.env": "OPENAI_API_KEY=cloned\n",
        f"profiles_run_elsewhere/{marked}.json": '{"plugin":"remote"}',
    }))
    argv = ["profile", "create", "work", "--no-alias"]
    if source:
        argv.extend(["--clone-from", "coder"])
    out, entries = both(tmp_path, prepare, argv, normalize=without_main_internals,
                        copies=("h/profiles/coder", "h/profiles/work") if source else None)
    assert out[2] == 0
    raw = entries["h/profiles/work/.env"][2]
    if expected is not None:
        assert raw == expected
    else:
        assert b"OPENAI_API_KEY" not in raw
