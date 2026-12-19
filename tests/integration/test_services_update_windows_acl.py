"""After an elevated Windows update, the person's access to every entry of their home (`main`
`repair_windows_home_acl` over `hermes_dir_acl.grant_tree_user_access`), on a real tree: every directory and
file is granted once, and nothing through a link: a symlink (a junction on Windows) is neither entered nor
granted, a hard-linked file is not granted (its other names live outside the home), and a directory holding
either below it is granted for itself only, never inheritably (an inheritable grant would propagate down to
them). No Windows here: the grant itself (`icacls`) is the one stand-in, recording what it is asked."""

import os
from pathlib import Path

import pytest

from hermes.services.update import windows_acl

pytestmark = pytest.mark.platforms("posix")


def _home(tmp_path: Path) -> tuple[Path, Path]:
    home, outside = tmp_path / "home", tmp_path / "outside"
    for folder in ("sessions", "skills/notes/alpha", "cron", "linked/deeper"):
        (home / folder).mkdir(parents=True)
    outside.mkdir()
    (outside / "secret.txt").write_text("not the home's")
    (home / "config.yaml").write_text("model: {}\n")
    (home / "sessions" / "s1.json").write_text("{}")
    (home / "skills" / "notes" / "alpha" / "SKILL.md").write_text("alpha")
    (home / "cron" / "jobs.json").write_text("{}")
    (home / "linked" / "deeper" / "escape").symlink_to(outside)  # a junction out of the home
    os.link(outside / "secret.txt", home / "cron" / "secret-link.txt")  # a hard link to a file outside
    return home, outside


def test_every_entry_is_granted_once_and_nothing_through_a_link(tmp_path: Path) -> None:
    home, _outside = _home(tmp_path)
    asked: list[tuple[Path, bool]] = []
    done = windows_acl.repair(home, lambda path, inheritable: asked.append((path, inheritable)))
    granted = {path.relative_to(home).as_posix() or ".": inheritable for path, inheritable in asked}
    assert granted == {
        # a directory with nothing linked below it: inheritable
        "sessions": True, "skills": True, "skills/notes": True, "skills/notes/alpha": True,
        # files, and every directory from a link up to the home itself: that entry alone
        "sessions/s1.json": False, "skills/notes/alpha/SKILL.md": False, "config.yaml": False,
        "cron/jobs.json": False, ".": False, "cron": False, "linked": False, "linked/deeper": False,
    }
    assert len(asked) == len(granted) == done.granted
    skipped = sorted(p.relative_to(home).as_posix() for p in done.skipped)
    assert skipped == ["cron/secret-link.txt", "linked/deeper/escape"]  # the link and the hard-linked file
    assert done.failed == []


def test_the_update_step_runs_only_elevated_and_says_what_stays_owed(tmp_path: Path) -> None:
    home, _outside = _home(tmp_path)
    lines: list[str] = []
    asked: list[Path] = []
    assert windows_acl.repair_home(home, lines.append, elevated=False, grant=lambda p, d: asked.append(p))
    assert asked == [] and lines == []  # not elevated: nothing to repair, nothing walked
    assert windows_acl.repair_home(home, lines.append, elevated=True, grant=lambda p, d: asked.append(p))
    assert len(asked) == 12 and lines == []

    def refused(path: Path, _is_dir: bool) -> None:
        raise PermissionError(13, "Access is denied", str(path))

    assert not windows_acl.repair_home(home, lines.append, elevated=True, grant=refused)
    assert len(lines) == 1 and lines[0].startswith(
        f"  ⚠ Update follow-up 'windows_home_acl' did not finish: could not restore user access to {home}: ")
    assert lines[0].endswith("(run `hermes update` again from an elevated terminal to retry it)")


def test_a_home_that_is_itself_a_link_is_walked_at_its_real_directory(tmp_path: Path) -> None:
    home, _outside = _home(tmp_path)
    alias = tmp_path / "alias"
    alias.symlink_to(home)  # HERMES_HOME may be the person's own link
    asked: list[Path] = []
    done = windows_acl.repair(alias, lambda path, is_dir: asked.append(path))
    assert done.granted == 12 and all(path.is_relative_to(home) for path in asked)
