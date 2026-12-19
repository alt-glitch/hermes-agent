"""The config migration inside `hermes update`, against `main` (`_check_and_apply_config_migration`, which `main`
runs inside its completion, then its follow-up line when the migration is owed): the same screen, and every
profile's config.yaml and .env the same afterwards, for the invoking home and each sibling profile.

Our side is the new launcher's hidden `hermes update --migrate-configs`, exactly as the updater runs it.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.core.config.env import EnvFile
from hermes.core.config.yaml import parse

pytestmark = requires_main

NEW = Path(sys.executable).parent / "hermes"
# A coverage run's settings reach the child (it is the code under test); unset in every other run.
_MEASURED = {k: os.environ[k] for k in ("COVERAGE_PROCESS_START", "PYTHONPATH") if k in os.environ}

_MAIN = """
from hermes_cli import update_cmd_config, update_receipt
try:
    update_cmd_config._check_and_apply_config_migration(assume_yes=False, gateway_mode=False,
                                                        pre_update_snapshot_id=None)
except RuntimeError as owed:
    update_receipt.record_followup("config_migration", str(owed))
"""

# An old file the ladder has something to say about: settings it folds, resets and removes, an MCP server the
# old editor switched off.
_OLD = """_config_version: {stamp}
model:
  default: pinned-model
  provider: anthropic
delegation:
  max_async_children: 4
display:
  personality: kawaii
prompt_caching:
  cache_ttl: 5m
mcp_servers:
  files:
    command: npx
    args: [files-server]
    disabled: true
"""
_CURRENT = "_config_version: 57\nmodel:\n  default: current-model\n"
_MCP_AT_CURRENT = ("_config_version: 57\nmcp_servers:\n  files:\n    command: npx\n    args: [files-server]\n"
                   "    disabled: true\n")
_UNSTAMPED = "model:\n  default: unstamped-model\nagent:\n  max_turns: 30\n"

HOMES: dict[str, dict[str, str]] = {
    "old-everywhere": {
        "config.yaml": _OLD.format(stamp=40),
        ".env": "OPENROUTER_API_KEY=sk-x\n",
        "profiles/alpha/config.yaml": _OLD.format(stamp=50),
        "profiles/beta/config.yaml": _CURRENT,
        "profiles/gamma/config.yaml": _UNSTAMPED,
        "profiles/delta/SOUL.md": "never configured\n",
        "profiles/epsilon/config.yaml": "model: [unclosed\n",
    },
    "all-current": {"config.yaml": _CURRENT, "profiles/alpha/config.yaml": _CURRENT},
    "current-home-old-sibling": {"config.yaml": _CURRENT, "profiles/alpha/config.yaml": _OLD.format(stamp=30)},
    "stamp-independent-step": {"config.yaml": _MCP_AT_CURRENT, "profiles/alpha/config.yaml": _MCP_AT_CURRENT},
    "unreadable-home": {"config.yaml": "model: [unclosed\n", "profiles/alpha/config.yaml": _OLD.format(stamp=30)},
    "below-the-floor": {"config.yaml": _OLD.format(stamp=5), "profiles/alpha/config.yaml": _OLD.format(stamp=5)},
    "newer-build": {"config.yaml": "_config_version: 99\nmodel:\n  default: future\n"},
    "unstamped-home": {"config.yaml": _UNSTAMPED},
    "no-config": {"SOUL.md": "fresh\n"},
}


def _home(user: Path, files: dict[str, str]) -> Path:
    home = user / ".hermes"
    home.mkdir(parents=True)
    for rel, text in files.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    return home


def _screen(text: str, user: Path) -> list[str]:
    return [line.rstrip() for line in text.replace(str(user), "<user>").splitlines()
            if not line.startswith("⚠ hermes config:")]  # main's stderr echo of a warning it also prints


def _state(home: Path) -> dict[str, object]:
    found: dict[str, object] = {}
    for config in sorted(home.rglob("config.yaml")):
        rel = config.relative_to(home).as_posix()
        try:
            found[rel] = parse(config.read_text())
        except ValueError:
            found[rel] = config.read_text()
    for env in sorted(home.rglob(".env")):
        found[env.relative_to(home).as_posix()] = EnvFile.parse(env.read_bytes()).raw
    return found


@pytest.mark.parametrize("case", list(HOMES))
def test_the_update_migrates_every_profile_as_main_does(tmp_path: Path, case: str) -> None:
    main_user, ours_user = tmp_path / "main", tmp_path / "ours"
    main_home, home = _home(main_user, HOMES[case]), _home(ours_user, HOMES[case])
    base = {"LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC", "TERM": "dumb", "COLUMNS": "100",
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}

    env = environment() | base | {"BENCH_HOME": str(main_home), "BENCH_CWD": str(main_user), "HOME": str(main_user),
                                  "HERMES_HOME": str(main_home)}
    theirs = subprocess.run([str(launcher()), "python", "-c", _MAIN], env=env, capture_output=True, text=True,
                            timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert theirs.returncode == 0, theirs.stderr

    ours = subprocess.run([str(NEW), "update", "--migrate-configs"], cwd=ours_user, capture_output=True, text=True,
                          env=base | _MEASURED | {"PATH": "/usr/bin:/bin", "HOME": str(ours_user),
                                                  "HERMES_HOME": str(home)},
                          timeout=300, check=False, stdin=subprocess.DEVNULL)
    owed = "Update follow-up 'config_migration' did not finish" in theirs.stdout
    assert ours.returncode == (1 if owed else 0), ours.stdout + ours.stderr

    assert _screen(ours.stdout, ours_user) == _screen(theirs.stdout, main_user), theirs.stderr
    assert _state(home) == _state(main_home)
