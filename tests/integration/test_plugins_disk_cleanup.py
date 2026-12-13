"""`/disk-cleanup`, the bundled plugin's command, at the plugin's own interface (`hermes_plugin.testing`, as Hermes
calls it): main's six subcommands, its words, and its rules on a real profile directory: what quick deletes now
(test files), later (temp after 7 days, cron output after 14), never without a person (research, chrome profiles,
anything over 500 MB), what it refuses to track (outside the profile, missing), and the reply when the profile was
deleted under a running session (main's 8f239226bc, a81ecc281f): the profile is not created again."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hermes_plugin.testing import FakePlugin, load

from hermes.plugins.runtime.discover import bundled_root

PLUGIN = load(bundled_root() / "disk-cleanup")


def _call(home: Path, args: str) -> str:
    # The handle's data folder lives beside the profile: making it must not recreate a deleted profile.
    handle = FakePlugin.for_manifest(PLUGIN.manifest, home.parent / f".data-{home.name}", home=home)
    return PLUGIN.command("disk-cleanup", args, handle)


def _tracked(home: Path, rows: list[tuple[Path, str, int]]) -> None:
    """Write tracked.json as main left it: path, ISO timestamp *days* ago, category, size."""
    now = datetime.now(UTC)
    state = home / "disk-cleanup"
    state.mkdir(exist_ok=True)
    (state / "tracked.json").write_text(json.dumps([
        {"path": str(p), "timestamp": (now - timedelta(days=d)).isoformat(), "category": c, "size": p.stat().st_size}
        for p, c, d in rows]))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    return folder


def _file(home: Path, name: str, data: bytes = b"x") -> Path:
    path = home / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_help_and_an_unknown_subcommand(home: Path) -> None:
    assert _call(home, "").startswith("/disk-cleanup — ephemeral-file cleanup")
    assert _call(home, "frobnicate").startswith("Unknown subcommand: frobnicate\n\n/disk-cleanup")


def test_status_of_nothing_and_of_tracked_files(home: Path) -> None:
    assert "(nothing tracked yet)" in _call(home, "status") and "  (none)" in _call(home, "status")
    big, small = _file(home, "cache/big.bin", b"x" * 2048), _file(home, "test_a.py")
    _tracked(home, [(big, "temp", 0), (small, "test", 0)])
    status = _call(home, "status")
    assert status.splitlines()[2].split() == ["temp", "1", "2.0", "KB"]
    assert f"   1.   2.0 KB  [temp]  {big}" in status


def test_quick_deletes_by_category_and_age(home: Path) -> None:
    rows = [(_file(home, "test_now.py"), "test", 0), (_file(home, "cache/old.tmp"), "temp", 8),
            (_file(home, "cache/new.tmp"), "temp", 3), (_file(home, "cron/output/j/run.md"), "cron-output", 15),
            (_file(home, "cron/output/j/fresh.md"), "cron-output", 2), (_file(home, "notes/r.md"), "research", 40)]
    _tracked(home, rows)
    dry = _call(home, "dry-run")
    assert dry.startswith("Dry-run preview (nothing deleted):\n  Auto-delete : 3 files")
    assert "  Needs prompt: 1 files" in dry and "[research]" in dry
    done = _call(home, "quick")
    assert done == "[disk-cleanup] Cleaned 3 files + 0 empty dirs, freed 3.0 B."  # cache/ and cron/ are never swept
    gone = {p.name for p, _, _ in rows if not p.exists()}
    assert gone == {"test_now.py", "old.tmp", "run.md"}
    log = (home / "disk-cleanup" / "cleanup.log").read_text()
    assert "QUICK_SUMMARY: 3 files, 0 dirs, 3.0 B" in log


def test_deep_lists_what_needs_a_person(home: Path) -> None:
    profile = _file(home, "browser/profile/Cookies")
    _tracked(home, [(profile, "chrome-profile", 20), (_file(home, "test_x.py"), "test", 0)])
    deep = _call(home, "deep")
    assert deep.startswith("[disk-cleanup] Cleaned 1 files")
    assert "1 item(s) need confirmation" in deep and f"  [chrome-profile] {profile}" in deep
    assert deep.endswith("Run `/disk-cleanup forget <path>` to skip, or delete manually via terminal.")
    assert profile.exists()


def test_track_and_forget(home: Path, tmp_path: Path) -> None:
    scratch = _file(home, "scratch/tmp_out.txt")
    assert _call(home, "track") == "Usage: /disk-cleanup track <path> <category>"
    assert _call(home, f"track {scratch} bogus").startswith("Unknown category 'bogus'. Allowed: ")
    assert _call(home, f"track {scratch} temp") == f"Tracked {scratch} as 'temp'."
    assert _call(home, f"track {scratch} temp").startswith("Not tracked (already present")
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("keep")
    assert _call(home, f"track {outside} temp").startswith("Not tracked")
    assert _call(home, "forget") == "Usage: /disk-cleanup forget <path>"
    assert _call(home, f"forget {scratch}") == f"Removed 1 tracking entry for {scratch}."
    assert _call(home, f"forget {scratch}") == f"Not found in tracking: {scratch}"
    assert scratch.exists() and outside.exists()


def test_a_corrupt_tracked_file_is_restored_from_its_backup(home: Path) -> None:
    keep = _file(home, "cache/a.tmp")
    _tracked(home, [(keep, "temp", 0)])
    _call(home, f"track {_file(home, 'cache/b.tmp')} temp")  # the save copies the good file to .bak
    (home / "disk-cleanup" / "tracked.json").write_text("{not json")
    assert "temp" in _call(home, "status")
    assert "WARN: tracked.json corrupted — restored from .bak" in (home / "disk-cleanup" / "cleanup.log").read_text()


@pytest.mark.parametrize("sub", ["quick", "deep", "forget /x"])
def test_a_deleted_profile_is_not_created_again(home: Path, sub: str) -> None:
    gone = home / "profiles" / "b"
    reply = _call(gone, sub)
    assert reply.startswith("Profile 'b' no longer exists; disk-cleanup stopped (files it already removed stay "
                            "removed).")
    assert _call(gone, "track /x test").startswith("Not tracked")
    assert not gone.exists()
