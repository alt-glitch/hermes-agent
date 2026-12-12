"""A queued skill review must stay with the profile that requested it."""

import json
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_profile_ownership import _mark
from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.services import maintenance
from hermes.tools.knowledge.skills import usage


def _library(root: Path) -> Path:
    skills = root / "skills"
    folder = skills / "tea"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: tea\ndescription: making tea\n---\nBoil water.\n")
    (skills / ".usage.json").write_text(json.dumps({
        "tea": {"created_at": "2020-01-01T00:00:00Z", "created_by": "agent", "use_count": 1}}))
    return skills


def test_a_queued_review_checks_backend_ownership_before_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    skills = _library(tmp_path)
    _mark(tmp_path, "default")

    def forbidden(_store: ConfigStore) -> None:
        pytest.fail("The old worker read its successor's credentials")

    monkeypatch.setattr(ConfigStore, "env", forbidden)
    with pytest.raises(ValueError, match="runs elsewhere"):
        maintenance.review(Home.at(tmp_path), {})
    assert not (skills / ".curator_state").exists()


@pytest.mark.parametrize("transfer", ["marker", "replace"])
def test_handoff_waiting_for_the_usage_lock_prevents_archival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transfer: str,
) -> None:
    home = Home.at(tmp_path / "root")
    skills = _library(home.path)
    before = (skills / ".usage.json").read_bytes()
    update = usage._update

    def handoff(local: Path, change: Callable[[dict[str, Any]], None]) -> None:
        if transfer == "marker":
            _mark(home.path, "default")
        else:
            home.path.rename(tmp_path / "old")
            _library(home.path)
        update(local, change)

    monkeypatch.setattr(usage, "_update", handoff)
    with pytest.raises(ValueError, match=r"runs elsewhere|folder changed"):
        maintenance.review(home, {})
    assert (skills / "tea/SKILL.md").is_file()
    assert (skills / ".usage.json").read_bytes() == before
    assert not (skills / ".curator_state").exists()


def test_desktop_does_not_launch_a_review_after_handoff(tmp_path: Path) -> None:
    skills = _library(tmp_path)
    with closing(Client(tmp_path)) as client:
        _mark(tmp_path, "default")
        assert "error" in client.call("curator.run")
        assert not (skills / ".curator_state").exists()
        assert (skills / "tea/SKILL.md").is_file()


def test_delayed_background_review_keeps_the_requesting_directory_identity(tmp_path: Path) -> None:
    path = tmp_path / "home"
    skills = _library(path)
    args = maintenance.curator_args(ProfileOwner.bind(path))
    path.rename(tmp_path / "old")
    _library(path)
    env = {"HERMES_HOME": str(path)}
    assert maintenance.main(list(args), env) == 1
    assert not (skills / ".curator_state").exists()
    assert (skills / "tea/SKILL.md").is_file()
    assert maintenance.main(list(maintenance.curator_args(ProfileOwner.bind(path))), env) == 0
    assert (skills / ".archive/tea/SKILL.md").is_file()
