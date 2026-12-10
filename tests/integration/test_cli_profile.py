"""`hermes profile list`, differential: generated homes through the original code and through new code.

Each seed builds one home (assorted `model` shapes, display names, distributions, alias wrappers,
shells, tombstones, sticky profile, `-p`, HERMES_HOME at a profile, shared bot tokens, run-elsewhere
markers) and one gateway scenario backed by real helper processes whose command line reads as a
gateway. New code runs first under `HERMES_ASSERT_NEW=1`: it leaves the tree as it found it unless
it handed the run to the old code, which writes, and only where the old code warns about a broken
config.yaml or a missing sticky profile; the tree is then put back. The old code runs after. stdout, stderr
and exit code must be identical.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

NEW = Path(sys.executable).parent / "hermes"
REFS = Path("/home/dev/workspaces/_refs")
BASELINE = REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
# The helpers are stub children this test reaps: gateway-shaped command lines, nothing listening.
pytestmark = [pytest.mark.skipif(not BASELINE.exists(), reason="baseline tree not on this host"),
              pytest.mark.spawns_gateway_lookalike]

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
LAUNCHER = "import os, re, sys\n" + HELPER.replace("time.sleep(600)", "if False:\n    from hermes_cli.main import main\n"
                                                    "time.sleep(600)\nsys.exit(main())")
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
            write(home / "profile.yaml", rng.choice(["display_name: Wörk Bot\n", f"display_name: {name}\n", "display_name: 7\n"]))
        if rng.random() < 0.3:
            write(home / "distribution.yaml", rng.choice(["name: kit\nversion: 1.10\n", "name: kit\n", "name: ''\n", "- x\n"]))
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
    proc = subprocess.Popen(["sleep", "600"]) if scenario == "not-gateway" else spawn(case, flag, home / "gateway.lock" if held else None,
                                                                                        scenario == "launcher")
    procs.append(proc)
    started = int(Path(f"/proc/{proc.pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
    if scenario == "dead":
        proc.kill(), proc.wait()
    record = {"pid": proc.pid, "kind": "hermes-gateway", "argv": ["hermes", "gateway", "run"], "hermes_home": str(home),
              "start_time": started + (5000 if scenario == "start-mismatch" else 0)}
    record.update({"home-mismatch": {"hermes_home": str(case / "elsewhere")}, "foreign-pidns": {"pidns": "1"}}.get(scenario, {}))
    if scenario.startswith("state") or scenario in ("dead", "not-gateway"):
        write(home / "gateway_state.json", json.dumps(dict(record, gateway_state="stopped" if scenario == "state-stopped" else "running")))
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
        command, cwd, env = [str(NEW), *argv], Path(__file__).resolve().parents[2], dict(env, HERMES_ASSERT_NEW="1")
    else:
        base = dict(line.split("=", 1) for line in (REFS / "baseline.env").read_text().splitlines() if "=" in line)
        command, cwd = [str(BASELINE), *argv], REFS / "hermes-baseline"
        env = dict(env, **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                          check=False)
    return re.sub(r"\d{8}-\d{6}", "<stamp>", done.stdout), re.sub(r"\d{8}-\d{6}", "<stamp>", done.stderr), done.returncode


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


HANDED_OVER = {  # what the new handler leaves to the old code, and the file that brings it there
    "host-gateway record": ("u/.local/state/hermes/gateway-locks/host-gateway.json", "{}"),
    "${VAR} in a bot token": ("h/profiles/work/.env", "TELEGRAM_BOT_TOKEN=${T}\n"),
    "profile plugins and a shared token": ("h/profiles/work/plugins/p/plugin.yaml", "name: p\n"),
    "inline-source gateway": ("h/gateway.pid", None),
}


@pytest.mark.parametrize("name", HANDED_OVER)
def test_unported_cases_run_the_old_code(name: str, tmp_path: Path) -> None:
    for home in ("h", "h/profiles/work"):
        write(tmp_path / home / ".env", "TELEGRAM_BOT_TOKEN=1:a\n")
    relative, text = HANDED_OVER[name]
    procs = []
    if text is None:  # a live `python -c SRC gateway run` holding the lock: not a launcher this port knows
        procs.append(subprocess.Popen([sys.executable, "-c", HELPER, "gateway", "run"], stdout=subprocess.PIPE, text=True,
                                      env={"LOCK": str(tmp_path / "h" / "gateway.lock")}))
        assert procs[0].stdout.readline() == "ready\n"
        text = str(procs[0].pid)
    write(tmp_path / relative, text)
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(tmp_path / "h"))
    try:
        before = snapshot(tmp_path)
        new = run(["profile", "list"], env, new=True)
        assert snapshot(tmp_path) != before, "the new handler answered instead of handing over"
        restore(tmp_path, before)
        assert new == run(["profile", "list"], env, new=False)
    finally:
        for proc in procs:
            proc.kill()
            proc.wait()
