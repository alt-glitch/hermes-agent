"""Deterministic pruning and standalone curation must agree on scheduled skill references."""

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from tests.integration.test_curator_ownership import _library

from hermes.core.home import Home
from hermes.services import maintenance
from hermes.tools.knowledge.skills import manage


@pytest.mark.parametrize("address", ["tea", "recipes:tea", "absolute"])
def test_a_job_added_while_waiting_for_a_skill_lock_blocks_a_stale_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str,
) -> None:
    home = Home.at(tmp_path)
    local = _library(home.path)
    (local / "recipes").mkdir()
    source = local / "recipes/tea"
    (local / "tea").rename(source)
    jobs = home.mkdir("cron") / "jobs.json"
    link = str(source) if address == "absolute" else address
    original = json.dumps({"jobs": [{"id": "brew", "enabled": False, "skills": [link]}]})
    locked = manage._locked

    @contextmanager
    def wait(*args, **kwargs):
        with locked(*args, **kwargs):
            jobs.write_text(original)
            yield

    monkeypatch.setattr(manage, "_locked", wait)
    result = maintenance.review(home, {})
    assert "0 archived" in result and (source / "SKILL.md").is_file()
    assert jobs.read_text() == original


def test_corrupt_job_file_stops_pruning_with_a_recoverable_message(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    local = _library(home.path)
    jobs = home.mkdir("cron") / "jobs.json"
    jobs.write_bytes(b"broken")
    with pytest.raises(ValueError, match="scheduled jobs"):
        maintenance.review(home, {})
    assert jobs.read_bytes() == b"broken" and (local / "tea/SKILL.md").exists()
