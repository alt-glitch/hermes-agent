"""The config migration inside `hermes update`, against `main` (`_check_and_apply_config_migration`, which `main`
runs inside its completion, then its follow-up line when the migration is owed): the same screen, and every
profile's config.yaml and .env the same afterwards, for the invoking home and each sibling profile.

Our side is the new launcher's hidden `hermes update --migrate-configs`, exactly as the updater runs it.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.core.config.env import EnvFile
from hermes.core.config.yaml import parse
from hermes.services.update.backups import Mode, PreUpdate
from hermes.services.update.restore import restore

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
    # a sibling whose sections have the wrong types, swept before an old one: the later one still migrates
    "wrong-typed-sibling-first": {
        "config.yaml": _CURRENT,
        "profiles/aaa/config.yaml": "_config_version: 40\nmodel: just-a-name\nmcp_servers: []\ndisplay: 3\n",
        "profiles/bbb/config.yaml": _OLD.format(stamp=30),
    },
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


_MAIN_WITH_NETS = """
import argparse
from hermes_cli import update_cmd_config, update_cmd_maint, update_receipt
snapshot = update_cmd_maint._run_pre_update_backup(argparse.Namespace(no_backup=False, backup=False))
try:
    update_cmd_config._check_and_apply_config_migration(assume_yes=False, gateway_mode=False,
                                                        pre_update_snapshot_id=snapshot)
except RuntimeError as owed:
    update_receipt.record_followup("config_migration", str(owed))
"""

# What the ladder legitimately changes inside settings the safety nets protect: a MoA preset's retired Codex
# advisor (v56) and a model block with its key inline; jobs for the cron nets. Invoking home and a sibling.
_PROTECTED = """_config_version: 55
model:
  default: pinned-model
  provider: anthropic
  api_key: sk-inline-key
moa:
  presets:
    default:
      reference_models:
        - provider: openai-codex
          model: gpt-5.5
        - provider: anthropic
          model: claude-pick
"""
_JOBS = '{"jobs": [{"id": "j0", "name": "digest", "prompt": "summarise", "schedule": "every 1h"}]}'


def test_the_ladder_then_the_nets_end_where_mains_do(tmp_path: Path) -> None:
    """`main`'s sequence inside its update: the pre-update snapshot, every profile's migration, then the safety
    nets against that snapshot. A step that rewrites a protected setting (the v56 MoA move) must come out the same
    on both sides, and the nets must say the same about it (nothing, or the same restore)."""
    files = {"config.yaml": _PROTECTED, "cron/jobs.json": _JOBS, "profiles/alpha/config.yaml": _PROTECTED,
             "profiles/alpha/cron/jobs.json": _JOBS}
    main_user, ours_user = tmp_path / "main", tmp_path / "ours"
    main_home, home = _home(main_user, files), _home(ours_user, files)
    base = {"LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC", "TERM": "dumb", "COLUMNS": "100",
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}
    env = environment() | base | {"BENCH_HOME": str(main_home), "BENCH_CWD": str(main_user), "HOME": str(main_user),
                                  "HERMES_HOME": str(main_home)}
    theirs = subprocess.run([str(launcher()), "python", "-c", _MAIN_WITH_NETS], env=env, capture_output=True,
                            text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert theirs.returncode == 0, theirs.stderr

    lines: list[str] = []
    backup = PreUpdate(home, home, Mode.QUICK, 5, {"HOME": str(ours_user)})
    backup.take(lines.append)
    ours = subprocess.run([str(NEW), "update", "--migrate-configs"], cwd=ours_user, capture_output=True, text=True,
                          env=base | _MEASURED | {"PATH": "/usr/bin:/bin", "HOME": str(ours_user),
                                                  "HERMES_HOME": str(home)},
                          timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert ours.returncode == 0, ours.stdout + ours.stderr
    lines += ours.stdout.splitlines()
    assert backup.saved is not None
    restore(home, home, backup.saved, lines.append)

    masked = [re.sub(r"\d{8}-\d{6}-pre-update", "<snapshot>", line) for line in _screen("\n".join(lines), ours_user)]
    expected = [re.sub(r"\d{8}-\d{6}-pre-update", "<snapshot>", line) for line in _screen(theirs.stdout, main_user)]
    assert masked == expected
    assert _effective(home) == _effective(main_home)


def _effective(home: Path) -> dict[str, object]:
    """Each config as data with a `${NAME}` the rewrite's store keeps in `.env` resolved (main writes the key inline,
    this tree beside it; both mean the same key)."""
    found: dict[str, object] = {}
    for config in (home / "config.yaml", home / "profiles" / "alpha" / "config.yaml"):
        env_file = config.parent / ".env"
        values = EnvFile.parse(env_file.read_bytes()).raw if env_file.exists() else {}
        text = re.sub(r"\$\{(\w+)\}", lambda m, known=values: known.get(m[1], m[0]), config.read_text())
        found[config.relative_to(home).as_posix()] = parse(text)
    return found


# The update window's writer: something empties the jobs of the invoking home and of a sibling after the snapshot.
_EMPTY_JOBS = """
for jobs in (home / "cron" / "jobs.json", home / "profiles" / "alpha" / "cron" / "jobs.json"):
    jobs.write_text('{"jobs": []}')
"""

_MAIN_COMPLETION = """
import argparse, json, pathlib
from hermes_cli import update_cmd_config, update_cmd_maint, update_receipt
home = pathlib.Path({home!r})
snapshot = update_cmd_maint._run_pre_update_backup(argparse.Namespace(no_backup=False, backup=False))
{damage}
update_cmd_maint._verify_and_restore_state_dbs_post_update(snapshot)
print()
print("→ Syncing bundled skills...")
update_cmd_maint._print_bundled_skills_sync_report()
update_cmd_maint._sync_profiles_after_update()
try:
    update_cmd_config._check_and_apply_config_migration(assume_yes=False, gateway_mode=False,
                                                        pre_update_snapshot_id=snapshot)
except RuntimeError as owed:
    update_receipt.record_followup("config_migration", str(owed))
"""

# What main's updater hands the completion at the crossing (its request's snapshot_id and sibling_snapshots).
_MAIN_BACKUP_ONLY = """
import argparse, json
from hermes_cli import update_cmd_config, update_cmd_maint
snapshot = update_cmd_maint._run_pre_update_backup(argparse.Namespace(no_backup=False, backup=False))
print(json.dumps({"snapshot": snapshot, "siblings": dict(update_cmd_config._LAST_SIBLING_SNAPSHOTS)}))
"""


def test_the_first_update_from_main_completes_as_mains_completion_does(tmp_path: Path) -> None:
    """At the crossing `main`'s updater takes the pre-update snapshots, then hands its completion to this tree
    (the bridge), which runs `hermes update --complete-from-main` with those snapshots. Against `main` completing
    the same update itself (its state.db guard, every profile's migration and the safety nets): the same screen,
    jobs lost in the update window restored in the home and the sibling, and the same configs. Both read the bundled
    skills from one small bundle (`HERMES_BUNDLED_SKILLS`: the two trees ship different skills)."""
    bundle = tmp_path / "bundle" / "notes" / "alpha"
    bundle.mkdir(parents=True)
    (bundle / "SKILL.md").write_text("---\nname: alpha\ndescription: alpha for the test\n---\n\nalpha\n")
    files = {"config.yaml": _PROTECTED, "cron/jobs.json": _JOBS, "profiles/alpha/config.yaml": _PROTECTED,
             "profiles/alpha/cron/jobs.json": _JOBS}
    main_user, ours_user = tmp_path / "main", tmp_path / "ours"
    main_home, home = _home(main_user, files), _home(ours_user, files)
    base = {"LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC", "TERM": "dumb", "COLUMNS": "100",
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
            "HERMES_BUNDLED_SKILLS": str(tmp_path / "bundle")}

    def main_env(user: Path, at: Path) -> dict[str, str]:
        return environment() | base | {"BENCH_HOME": str(at), "BENCH_CWD": str(user), "HOME": str(user),
                                       "HERMES_HOME": str(at)}

    script = _MAIN_COMPLETION.format(home=str(main_home), damage=_EMPTY_JOBS)
    theirs = subprocess.run([str(launcher()), "python", "-c", script], env=main_env(main_user, main_home),
                            capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert theirs.returncode == 0, theirs.stderr

    backup = subprocess.run([str(launcher()), "python", "-c", _MAIN_BACKUP_ONLY], env=main_env(ours_user, home),
                            capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert backup.returncode == 0, backup.stderr
    *backup_screen, snapshots = backup.stdout.rstrip("\n").splitlines()
    exec(_EMPTY_JOBS, {"home": home})
    ours = subprocess.run([str(NEW), "update", "--complete-from-main", snapshots], cwd=ours_user,
                          capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL,
                          env=base | _MEASURED | {"PATH": "/usr/bin:/bin", "HOME": str(ours_user),
                                                  "HERMES_HOME": str(home)})
    assert ours.returncode == 0, ours.stdout + ours.stderr

    def masked(text: str, user: Path) -> list[str]:
        return [re.sub(r"\d{8}-\d{6}-pre-update", "<snapshot>", line) for line in _screen(text, user)]

    assert masked("\n".join([*backup_screen, *ours.stdout.splitlines()]), ours_user) == masked(theirs.stdout, main_user)
    for where in (home, home / "profiles" / "alpha"):
        assert [job["id"] for job in json.loads((where / "cron" / "jobs.json").read_text())["jobs"]] == ["j0"], where
    assert _effective(home) == _effective(main_home)
