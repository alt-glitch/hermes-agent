"""`hermes` against `main` across homes and profiles: the same argv, environment and home through
both trees, exit code and output compared."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

REPO = Path(__file__).resolve().parents[2]
NEW = Path(sys.executable).parent / "hermes"
CAPTURE_ENV = {"COLUMNS": "100", "LINES": "50", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC",
               "HERMES_NO_UPDATE_CHECK": "1"}
pytestmark = requires_main


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON", "__HERMES"))}
    env.update(CAPTURE_ENV)
    env.update(extra)
    return env


def run_new(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(NEW), *args], env=env, cwd=REPO, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def run_main(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    base = environment()
    merged = dict(env, PYTHONPATH=base["PYTHONPATH"], __HERMES_ACTIVATED=base["__HERMES_ACTIVATED"],
                  HERMES_RUNTIME_DIR=base["HERMES_RUNTIME_DIR"])
    return subprocess.run([str(hermes()), *args], env=merged, cwd=CHECKOUT, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=180)


def make_profile(root: Path, name: str, model: str = "") -> Path:
    home = root / "profiles" / name
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(f"model:\n  default: {model or name}\n")
    return home


def homes_matrix(tmp: Path) -> list[tuple[str, list[str], dict[str, str]]]:
    """(label, argv prefix, env) cases over the home and profile rules."""
    root = tmp / "root"
    root.mkdir()
    make_profile(root, "work")
    make_profile(root, "other")
    sticky = tmp / "sticky"
    sticky.mkdir()
    make_profile(sticky, "work")
    (sticky / "active_profile").write_text("work\n")
    stale = tmp / "stale"
    stale.mkdir()
    (stale / "active_profile").write_text("gone\n")
    bom = tmp / "bom"
    bom.mkdir()
    make_profile(bom, "work")
    (bom / "active_profile").write_bytes(b"\xef\xbb\xbfwork\r\n")
    link = tmp / "link"
    link.symlink_to(root)
    account = tmp / "account"
    (account / ".hermes" / "profiles").mkdir(parents=True)
    make_profile(account / ".hermes", "work")
    r = str(root)
    return [
        ("root", [], {"HERMES_HOME": r}),
        ("trailing slash", [], {"HERMES_HOME": r + "/"}),
        ("dotdot", [], {"HERMES_HOME": f"{r}/profiles/../"}),
        ("profile home", [], {"HERMES_HOME": f"{r}/profiles/work"}),
        ("profile home dotdot", [], {"HERMES_HOME": f"{r}/profiles/other/../work"}),
        ("symlinked root", ["-p", "work"], {"HERMES_HOME": str(link)}),
        ("-p", ["-p", "work"], {"HERMES_HOME": r}),
        ("-p upper", ["-p", "WORK"], {"HERMES_HOME": r}),
        ("--profile=", ["--profile=work"], {"HERMES_HOME": r}),
        ("-p default", ["-p", "default"], {"HERMES_HOME": f"{r}/profiles/work"}),
        ("-p over profile home", ["-p", "other"], {"HERMES_HOME": f"{r}/profiles/work"}),
        ("-p missing", ["-p", "nosuch"], {"HERMES_HOME": r}),
        ("-p invalid", ["-p", "Bad!"], {"HERMES_HOME": r}),
        ("--profile= invalid", ["--profile=Bad!"], {"HERMES_HOME": r}),
        ("sticky", [], {"HERMES_HOME": str(sticky)}),
        ("sticky with BOM and CRLF", [], {"HERMES_HOME": str(bom)}),
        ("sticky under supervisor", [], {"HERMES_HOME": str(sticky), "HERMES_SUPERVISED_CHILD": "1"}),
        ("sticky under profile pin", [], {"HERMES_HOME": str(sticky), "HERMES_GATEWAY_PROFILE_PIN": "yes"}),
        ("stale sticky", [], {"HERMES_HOME": str(stale)}),
        ("tilde", [], {"HERMES_HOME": "~/.hermes", "HOME": str(account)}),
        ("variable", [], {"HERMES_HOME": "$HX/.hermes", "HX": str(account)}),
        ("platform default", [], {"HOME": str(account)}),
        ("platform default -p", ["-p", "work"], {"HOME": str(account)}),
        ("suffix", [], {"HOME": str(account), "HERMES_DATA_DIR_SUFFIX": "-dev"}),
    ]


def without_dotdot(proc: subprocess.CompletedProcess[str]) -> subprocess.CompletedProcess[str]:
    """The output without whitespace (help text rewraps, even inside a long path) and with every
    `dir/..` applied."""
    text, previous = "".join(proc.stdout.split()), None
    while text != previous:
        previous, text = text, re.sub(r"/[^/]+/\.\.(?=/)", "", text)
    return subprocess.CompletedProcess(proc.args, proc.returncode, text, proc.stderr)


@pytest.mark.parametrize("command", [["config", "path"], ["config", "env-path"], ["--help"], ["chat", "--help"],
                                     ["send", "--help"], ["slack", "manifest", "--help"]])
def test_paths_match_main_across_homes_and_profiles(command, tmp_path):
    failures = []
    for label, prefix, extra in homes_matrix(tmp_path):
        env = clean_env(**extra)
        env.setdefault("HOME", str(tmp_path / "account"))
        old, new = run_main(prefix + command, env), run_new(prefix + command, env)
        if "dotdot" in label:  # intended: the home is spelled with its `..` applied (the same file)
            old, new = without_dotdot(old), without_dotdot(new)
        if label == "--profile= invalid":  # intended: refused like `-p` (exit 2 and the hint), PP-04
            assert (new.returncode, new.stderr.splitlines()[-1]) == (2, "Run `hermes profile list` to see your profiles.")
            continue
        if (old.returncode, old.stdout, old.stderr) != (new.returncode, new.stdout, new.stderr):
            failures.append(f"{label}: old {old.returncode} {old.stdout!r} {old.stderr[-200:]!r}\n"
                            f"{' ' * len(label)}  new {new.returncode} {new.stdout!r} {new.stderr[-200:]!r}")
    assert not failures, "\n".join(failures)


