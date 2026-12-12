"""Human review of profile-owned skill and memory proposals."""

import json
import uuid
from pathlib import Path

import pytest
from tests.integration.test_tools_skill_manage import _ctx, skill

from hermes.tools.knowledge.skills.manage import skill_manage


@pytest.mark.parametrize("bad", ["occupied", "redirected"])
def test_unavailable_pending_store_does_not_claim_a_skill_was_staged(tmp_path: Path, bad: str) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    directory = ctx.home.path / "pending"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    if bad == "occupied":
        directory.write_text("keep")
    else:
        try:
            directory.symlink_to(elsewhere, target_is_directory=True)
        except OSError as error:
            pytest.skip(f"No directory links here: {error}")
    result = json.loads(skill_manage({"action": "create", "name": "demo", "content": skill("demo")}, ctx))
    assert result["success"] is False and "stage" in result["error"]
    assert not result.get("staged") and "pending_id" not in result
    assert not list(elsewhere.iterdir()) and not (ctx.home.path / "skills/demo").exists()


def test_an_id_collision_never_overwrites_a_pending_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    directory = ctx.home.path / "pending/skills"
    directory.mkdir(parents=True)
    previous = directory / "11111111.json"
    previous.write_text("older proposal")
    ids = iter([uuid.UUID("1" * 32), uuid.UUID("2" * 32)])
    monkeypatch.setattr(uuid, "uuid4", lambda: next(ids))
    result = json.loads(skill_manage({"action": "create", "name": "demo", "content": skill("demo")}, ctx))
    assert previous.read_text() == "older proposal"
    assert result["staged"] and result["pending_id"] == "22222222"
    assert json.loads((directory / "22222222.json").read_text())["payload"]["name"] == "demo"
