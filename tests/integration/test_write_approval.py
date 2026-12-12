"""Human review of profile-owned skill and memory proposals."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client
from tests.integration.test_tools_skill_manage import _ctx, skill

from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge import pending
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


def command(client: Client, line: str) -> str:
    return client.ok("commands.run", {"line": line, "request": uuid.uuid4().hex})["output"]


def test_toggle_during_a_conversation_and_review_after_switching_it_off(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    client = Client(ctx.home.path)
    try:
        assert "write_approval set to 'on'" in command(client, "/skills approval on")
        proposal = {"action": "create", "name": "demo", "content": skill("demo")}
        first = json.loads(skill_manage(proposal, ctx))
        assert first["staged"]
        key = first["pending_id"]
        assert "write_approval set to 'off'" in command(client, "/skills mode off")
        assert key in command(client, "/skills pending")
        assert not (ctx.home.path / "skills/demo").exists()
        assert "Approved 1 skills write(s)." in command(client, f"/skills approve {key}")
        assert "No pending skills writes." in command(client, "/skills pending")
        assert (ctx.home.path / "skills/demo/SKILL.md").read_text() == skill("demo")
        assert json.loads(skill_manage({"action": "delete", "name": "demo"}, ctx))["success"]
        assert not (ctx.home.path / "skills/demo").exists()
    finally:
        client.close()


def test_two_reviewers_cannot_apply_the_same_skill_proposal_twice(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    folder = ctx.home.path / "skills/demo"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(skill("demo"))
    change = {"action": "patch", "name": "demo", "old_string": "Step one.", "new_string": "Step one. Step two."}
    key = json.loads(skill_manage(change, ctx))["pending_id"]
    clients = [Client(ctx.home.path), Client(ctx.home.path)]
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(lambda client: command(client, f"/skills approve {key}"), clients))
        assert sum("Approved 1" in answer for answer in answers) == 1
        assert (folder / "SKILL.md").read_text().count("Step two.") == 1
        assert not (ctx.home.path / f"pending/skills/{key}.json").exists()
    finally:
        for client in clients:
            client.close()


def test_failed_approval_stays_pending_and_reject_all_only_removes_valid_records(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    directory = ctx.home.path / "pending/skills"
    change = {"action": "patch", "name": "demo", "old_string": "Old", "new_string": "New"}
    key = json.loads(skill_manage(change, ctx))["pending_id"]
    wrong = directory / "00000000.json"
    wrong.write_text((directory / f"{key}.json").read_text())
    other = ctx.home.path / "pending/other.json"
    other.write_text("unrelated")
    client = Client(ctx.home.path)
    try:
        answer = command(client, "/skills approve all")
        assert "Approved 0" in answer and "Failed:" in answer and key in answer
        assert key in command(client, "/skills pending")
        assert "Rejected" not in command(client, "/skills reject ../other")
        assert "Rejected 1" in command(client, "/skills reject all")
        assert wrong.exists() and other.read_text() == "unrelated"
        assert not (directory / f"{key}.json").exists()
    finally:
        client.close()


def test_skill_diff_uses_the_previous_batch_operation_without_touching_disk(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    ops = [{"action": "create", "name": "demo", "content": skill("demo")},
           {"action": "patch", "name": "demo", "old_string": "one.", "new_string": "two."},
           {"action": "patch", "name": "demo", "old_string": "two.", "new_string": "three."}]
    key = json.loads(skill_manage({"operations": ops}, ctx))["pending_id"]
    client = Client(ctx.home.path)
    try:
        answer = command(client, f"/skills diff {key}")
        assert key in answer and "-Step one.\n+Step two." in answer and "-Step two.\n+Step three." in answer
        assert not (ctx.home.path / "skills/demo").exists()
        assert "Approved 1" in command(client, f"/skills apply {key}")
        assert (ctx.home.path / "skills/demo/SKILL.md").read_text() == skill("demo", "Step three.\n")
    finally:
        client.close()


def test_skill_diff_refuses_unrelated_file_and_bad_patch(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    folder = ctx.home.path / "skills/demo"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(skill("demo", "Anchor. Anchor.\n"))
    (ctx.home.path / "private.md").write_text("Unrelated contents.")
    client = Client(ctx.home.path)
    try:
        for path in ("../../private.md", ""):
            payload = {"action": "patch", "name": "demo", "file_path": path,
                       "old_string": "Anchor.", "new_string": "changed"}
            key = json.loads(skill_manage(payload, ctx))["pending_id"]
            answer = command(client, f"/skills diff {key}")
            assert "Unrelated contents." not in answer and "+changed" not in answer
            assert "would fail" in answer
    finally:
        client.close()


@pytest.mark.parametrize("replacement", ["folder", "contents"])
def test_review_cleanup_never_removes_a_replacement(tmp_path: Path, replacement: str) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    owner = ProfileOwner.bind(ctx.home.path)
    key = pending.stage(ctx, "skills", {"action": "patch", "replace_all": True}, "Patch")
    proposal, = pending.proposals(owner, "skills")
    directory = ctx.home.path / "pending/skills"
    claimed = directory / f"{key}.applying"

    def replace() -> bool:
        data = claimed.read_text()
        if replacement == "folder":
            directory.rename(tmp_path / "original")
            directory.mkdir()
        else:
            data = data.replace("true", "1")
        claimed.write_text(data)
        return True

    with pytest.raises(ValueError, match="changed"):
        pending.decide(owner, "skills", proposal, replace)
    assert claimed.exists()


def test_a_superseded_proposal_is_never_claimed_as_the_original(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    owner = ProfileOwner.bind(ctx.home.path)
    key = pending.stage(ctx, "skills", {"action": "create"}, "Original")
    proposal, = pending.proposals(owner, "skills")
    path = ctx.home.path / f"pending/skills/{key}.json"
    path.write_text(path.read_text().replace("Original", "Replacement"))
    with pytest.raises(ValueError, match="changed"):
        pending.decide(owner, "skills", proposal, lambda: pytest.fail("replayed a replacement"))
    assert "Replacement" in path.read_text()
