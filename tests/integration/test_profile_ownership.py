"""A marker follows a profile's home, not every other profile on the machine."""

import json
import os
import sys
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.core.profiles import ownership


def _mark(root: Path, name: str, *, owner: str = "remote") -> Path:
    marker = root / ownership.FOLDER / f"{name}.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"plugin": owner}))
    return marker


def test_a_marker_covers_every_name_for_the_directory_until_it_is_released(tmp_path: Path) -> None:
    root = tmp_path / "h"
    real, link = root / "profiles/real", root / "profiles/link"
    real.mkdir(parents=True)
    link.symlink_to(real, target_is_directory=True)
    alias = Home.at(link)
    marker = _mark(root, "link")
    for path in (real, link, alias, root / "profiles/LINK"):
        with pytest.raises(ownership.RunsElsewhere) as caught:
            ownership.require_local(path)
        assert "'remote' plugin" in str(caught.value)
        assert str(marker) in str(caught.value)
        assert "do not delete it while the plugin still runs" in str(caught.value)
    ownership.require_local(root)
    ownership.require_local(root / "profiles/other")
    link.unlink()
    ownership.require_local(real)
    link.symlink_to(real, target_is_directory=True)
    marker.unlink()
    ownership.require_local(alias)
    _mark(root, "real")
    with pytest.raises(ownership.RunsElsewhere):
        ownership.require_local(alias)


def test_default_marker_and_a_nested_external_home_do_not_cover_other_roots(tmp_path: Path) -> None:
    root = tmp_path / "one"
    external = tmp_path / "elsewhere"
    external.mkdir()
    marker = _mark(external, "default")
    link = root / "profiles/satellite"
    link.parent.mkdir(parents=True)
    link.symlink_to(external, target_is_directory=True)
    with pytest.raises(ownership.RunsElsewhere):
        ownership.require_local(link)
    ownership.require_local(root)
    marker.unlink()
    _mark(root, "default")
    ownership.require_local(link)
    with pytest.raises(ownership.RunsElsewhere):
        ownership.require_local(root)


def test_temporary_files_and_invalid_names_do_not_mark_profiles(tmp_path: Path) -> None:
    folder = tmp_path / ownership.FOLDER
    folder.mkdir()
    for filename in (".ops.json", "OPS.json", "ops.json.tmp", "ops", "ops.bak.json"):
        (folder / filename).write_text("{}")
    home = tmp_path / "profiles/ops"
    ownership.require_local(home)
    marker = folder / "ops.json"
    marker.write_text("{")
    with pytest.raises(ownership.RunsElsewhere, match="could not be read"):
        ownership.require_local(home)
    marker.unlink()
    marker.symlink_to(tmp_path / "gone")
    with pytest.raises(ownership.RunsElsewhere, match="could not be read"):
        ownership.require_local(home)


def test_an_unreadable_marker_directory_distinguishes_sandbox_denial_from_io_failure(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = _mark(tmp_path, "ops")
    home = tmp_path / "profiles/ops"
    listdir = os.listdir
    cause: OSError = PermissionError()

    def denied(path):
        if path == marker.parent:
            raise cause
        return listdir(path)

    monkeypatch.setattr(os, "listdir", denied)
    ownership.require_local(home)
    cause = OSError("read failed")
    for path in (tmp_path, home, tmp_path / "profiles/other"):
        with pytest.raises(ownership.RunsElsewhere, match="read failed"):
            ownership.require_local(path)


def test_a_profile_cannot_start_a_shell_hook_through_an_alias_of_a_marked_home(tmp_path: Path) -> None:
    from hermes.tools import shell_hooks as hooks

    root = tmp_path / "h"
    home = root / "profiles/real"
    home.mkdir(parents=True)
    (root / "profiles/ops").symlink_to(home, target_is_directory=True)
    _mark(root, "ops")
    (tmp_path / "hook.py").write_text("from pathlib import Path\nPath('ran').touch()\n")
    runner = hooks.Runner(Home.at(home), tmp_path, {})
    script = hooks.Script("pre_tool_call", f"{sys.executable} hook.py")
    result = runner.run(script, {})
    assert not (tmp_path / "ran").exists()
    assert "runs elsewhere" in result.err
