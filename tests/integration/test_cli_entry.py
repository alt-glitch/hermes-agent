"""The real `hermes` command: new commands run on new code only, and match the old code.

Each new command runs as a process under `HERMES_ASSERT_NEW=1`, which fails the run if any old
module was imported, and its output is compared with the golden capture from the old code. The
profile and home rules are checked differentially: the same command, environment and home
through the frozen baseline tree and through this tree, outputs compared.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NEW = Path(sys.executable).parent / "hermes"
REFS = Path("/home/dev/workspaces/_refs")
BASELINE_TREE = REFS / "hermes-baseline"
BASELINE_ENV = REFS / "baseline.env"
BASELINE_HERMES = (REFS / "baseline-home/installs/d556304942465951/environments/"
                   "7157f3a74a714911bda81c415b8b479c/venv/bin/hermes")
CAPTURE_ENV = {"COLUMNS": "100", "LINES": "50", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC",
               "HERMES_NO_UPDATE_CHECK": "1"}
needs_baseline = pytest.mark.skipif(not BASELINE_HERMES.exists(), reason="baseline tree not on this host")


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON", "__HERMES"))}
    env.update(CAPTURE_ENV)
    env.update(extra)
    return env


def run_new(args: list[str], env: dict[str, str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(NEW), *args], env=env, cwd=cwd or REPO, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def run_baseline(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    base = dict(line.split("=", 1) for line in BASELINE_ENV.read_text().splitlines() if "=" in line)
    merged = dict(env, PYTHONPATH=base["PYTHONPATH"], __HERMES_ACTIVATED=base["__HERMES_ACTIVATED"],
                  HERMES_RUNTIME_DIR=base["HERMES_RUNTIME_DIR"])
    return subprocess.run([str(BASELINE_HERMES), *args], env=merged, cwd=BASELINE_TREE, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=180)


@pytest.fixture
def capture_home():
    """A home spelled like the capture harness's (help text wraps by its length)."""
    root = Path("/tmp/hermes-contract")
    root.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="h", dir=root))
    (run / "home").mkdir()
    yield run / "home"
    shutil.rmtree(run, ignore_errors=True)


def golden(section: str, name: str) -> str:
    text = (REPO / "contracts" / section / name).read_text()
    return text.split("\n", 2)[2] if section == "outputs" else text


NEW_COMMANDS = {
    "config path": ("outputs", "config-path.txt"),
    "config env-path": ("outputs", "config-env-path.txt"),
    "completion bash": ("outputs", "completion-bash.txt"),
    "completion zsh": ("outputs", "completion-zsh.txt"),
    "completion fish": ("outputs", "completion-fish.txt"),
    "--help": ("cli", "hermes.txt"),
    "config --help": ("cli", "hermes__config.txt"),
    "gateway run --help": ("cli", "hermes__gateway__run.txt"),
    "mcp add --help": ("cli", "hermes__mcp__add.txt"),
    "desktop --help": ("cli", "hermes__desktop.txt"),
}


@pytest.mark.parametrize("command", sorted(NEW_COMMANDS))
def test_new_command_runs_on_new_code_and_matches_golden(command, capture_home):
    proc = run_new(command.split(), clean_env(HERMES_HOME=str(capture_home), HERMES_ASSERT_NEW="1"))
    assert proc.returncode == 0, proc.stderr
    out = "\n".join(line.rstrip() for line in proc.stdout.replace(str(capture_home), "$HERMES_HOME").splitlines())
    assert out + "\n" == golden(*NEW_COMMANDS[command])


def test_assert_new_fails_a_run_that_imported_old_code():
    probe = ("import os, sys; os.environ['HERMES_ASSERT_NEW'] = '1'; from hermes_agent.cli import entry; "
             "print(entry._assert_new(0)); import hermes_time; print(entry._assert_new(0))")
    proc = subprocess.run([sys.executable, "-c", probe], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert proc.stdout.split() == ["0", str(70)], proc.stderr
    assert "hermes_time" in proc.stderr


def test_legacy_command_runs_the_old_code(capture_home):
    proc = run_new(["sessions", "list"], clean_env(HERMES_HOME=str(capture_home)))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.replace(str(capture_home), "$HERMES_HOME") == golden("outputs", "sessions-list.txt")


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


@needs_baseline
@pytest.mark.parametrize("command", [["config", "path"], ["config", "env-path"], ["--help"], ["chat", "--help"],
                                     ["send", "--help"], ["slack", "manifest", "--help"]])
def test_paths_match_the_old_code_across_homes_and_profiles(command, tmp_path):
    failures = []
    for label, prefix, extra in homes_matrix(tmp_path):
        env = clean_env(**extra)
        env.setdefault("HOME", str(tmp_path / "account"))
        old, new = run_baseline(prefix + command, env), run_new(prefix + command, dict(env, HERMES_ASSERT_NEW="0"))
        if "dotdot" in label:  # intended: the new code spells the home with its `..` applied (the same file)
            old, new = without_dotdot(old), without_dotdot(new)
        if (old.returncode, old.stdout, old.stderr) != (new.returncode, new.stdout, new.stderr):
            failures.append(f"{label}: old {old.returncode} {old.stdout!r} {old.stderr[-200:]!r}\n"
                            f"{' ' * len(label)}  new {new.returncode} {new.stdout!r} {new.stderr[-200:]!r}")
    assert not failures, "\n".join(failures)


ONESHOT_PROBE = """
import sys, types
fake = types.ModuleType("hermes_agent.agent.oneshot")
def run(prompt, home, options):
    print(repr(prompt), home.profile.name, options)
    return 7
fake.run = run
sys.modules["hermes_agent.agent.oneshot"] = fake
sys.argv = ["hermes", *sys.argv[1:]]
from hermes_agent.cli.entry import main
main()
"""


def test_oneshot_runs_the_agents_oneshot_when_it_exists(capture_home):
    """The `-z` row: `hermes_agent.agent.oneshot.run(prompt, home, options)` once that module exists."""
    (capture_home / "profiles" / "work").mkdir(parents=True)
    (capture_home / "profiles" / "work" / "config.yaml").write_text("model: {}\n")
    argv = ["-p", "work", "-z", "say hi", "-m", "m1", "--yolo", "-s", "a,b", "-s", "c", "--safe-mode"]
    proc = subprocess.run([sys.executable, "-c", ONESHOT_PROBE, *argv], cwd=REPO, capture_output=True, text=True,
                          env=clean_env(HERMES_HOME=str(capture_home), HERMES_ASSERT_NEW="1"), timeout=60)
    assert proc.returncode == 7, proc.stderr
    assert proc.stdout.strip() == (
        "'say hi' work OneshotOptions(model='m1', provider=None, reasoning=None, toolsets=None, skills=('a,b', 'c'), "
        "usage_file=None, yolo=True, accept_hooks=False, pass_session_id=False, checkpoints=False, "
        "ignore_user_config=True, ignore_rules=True, safe_mode=True)")
    tui = subprocess.run([sys.executable, "-c", ONESHOT_PROBE, "-z", "hi", "--tui"], cwd=REPO, capture_output=True,
                         text=True, env=clean_env(HERMES_HOME=str(capture_home), HERMES_ASSERT_NEW="1"), timeout=120)
    assert "OneshotOptions" not in tui.stdout  # another launch mode: the old code's
