"""What `hermes update` saves before it moves any code, against `main`: the same screen for the same home and
`updates` settings (`main`'s `_run_pre_update_backup`, the step its update runs before the code swap).

Each side gets its own copy of one generated home under its own account home. Snapshot ids, zip stamps,
sizes and timings are the only things masked; every line is compared, in order.
"""

import re
import subprocess
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.core.config.store import ConfigStore
from hermes.services.update.backups import DEFAULT_KEEP, mode_of, save

pytestmark = requires_main

_MAIN = """
import argparse
from hermes_cli import update_cmd_maint
update_cmd_maint._run_pre_update_backup(argparse.Namespace(no_backup=False, backup=False))
"""

_MASKS = (
    (re.compile(r"\d{8}-\d{6}-pre-update"), "<snapshot>"),
    (re.compile(r"pre-update-\d{4}-\d{2}-\d{2}-\d{6}\.zip"), "pre-update-<stamp>.zip"),
    (re.compile(r"\([\d.]+ (?:B|KB|MB|GB|TB), [\d.]+s\)"), "(<size>, <seconds>)"),
)


def _home(user: Path, backup: str, profiles: tuple[str, ...], breakage: str) -> Path:
    home = user / ".hermes"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(f"model:\n  default: m\nupdates:\n  pre_update_backup: {backup}\n")
    (home / "cron").mkdir()
    (home / "cron" / "jobs.json").write_text('{"jobs": []}')
    for name in profiles:
        (home / "profiles" / name).mkdir(parents=True)
        (home / "profiles" / name / "config.yaml").write_text(f"model:\n  default: {name}\n")
    if breakage == "snapshot":
        (home / "state-snapshots").write_text("a file where the snapshots go")
    if breakage == "zip":
        (home / "backups").write_text("a file where the zips go")
    return home


def _screen(text: str, user: Path) -> list[str]:
    text = text.replace(str(user), "<user>")
    for pattern, mask in _MASKS:
        text = pattern.sub(mask, text)
    return text.splitlines()


def _main(user: Path, home: Path) -> list[str]:
    env = environment() | {
        "BENCH_HOME": str(home),
        "BENCH_CWD": str(user),
        "HOME": str(user),
        "HERMES_HOME": str(home),
        "LC_ALL": "C.UTF-8",
        "NO_COLOR": "1",
        "TZ": "UTC",
    }
    done = subprocess.run(
        [str(launcher()), "python", "-c", _MAIN], env=env, capture_output=True, text=True, timeout=300, check=False
    )
    assert done.returncode == 0, done.stderr
    return _screen(done.stdout, user)


def _ours(user: Path, home: Path) -> list[str]:
    updates = ConfigStore(home).user().get("updates") or {}
    assert isinstance(updates, dict)
    mode = mode_of(updates, backup=False, no_backup=False)
    lines: list[str] = []
    save(home, home, mode, DEFAULT_KEEP, lines.append, {"HOME": str(user)})
    return _screen("".join(line + "\n" for line in lines), user)


@pytest.mark.parametrize(
    ("backup", "profiles", "breakage"),
    [
        ("quick", (), ""),
        ("quick", ("alpha", "beta"), ""),
        ("full", ("alpha",), ""),
        ("off", ("alpha",), ""),
        ("full", (), "snapshot"),
        ("full", (), "zip"),
    ],
    ids=["quick", "quick-siblings", "full", "off", "snapshot-fails", "zip-fails"],
)
def test_the_pre_update_backup_screen_is_mains(
    tmp_path: Path, backup: str, profiles: tuple[str, ...], breakage: str
) -> None:
    theirs = _main(tmp_path / "main", _home(tmp_path / "main", backup, profiles, breakage))
    ours = _ours(tmp_path / "ours", _home(tmp_path / "ours", backup, profiles, breakage))
    assert ours == theirs


# Each value as it stands in config.yaml: unquoted yes/no/on/off/y/n are booleans to both readers; quoted,
# only main's alias table decides.
@pytest.mark.parametrize(
    "backup",
    [
        "y",
        "n",
        "on",
        "off",
        "yes",
        "no",
        "true",
        "'yes'",
        "'no'",
        "'snapshot'",
        "'Full '",
        "ZIP",
        "none",
        "disabled",
        "garbage",
        "'false'",
    ],
)
def test_every_setting_picks_mains_mode(tmp_path: Path, backup: str) -> None:
    theirs = _main(tmp_path / "main", _home(tmp_path / "main", backup, (), ""))
    ours = _ours(tmp_path / "ours", _home(tmp_path / "ours", backup, (), ""))
    assert ours == theirs, backup
