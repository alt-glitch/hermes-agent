"""Capability changes through a real profile backend, including non-CLI toolsets."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import ConfigStore


@pytest.fixture
def backend(tmp_path: Path) -> Iterator[Client]:
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


def test_toggle_preserves_other_selected_tools_and_custom_entries(backend: Client, tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "platform_toolsets:\n  cli: [video, terminal, kanban, personal, mcp-notes]\n"
        "  discord: [discord]\nmcp_servers:\n  notes: {enabled: false}\n"
    )
    before = {row["name"]: row for row in backend.ok("tools.list")["toolsets"]}
    assert before["video"]["enabled"] and before["kanban"]["enabled"]
    assert before["discord"]["enabled"]
    assert backend.ok("tools.enable", {"name": "terminal", "enabled": False})["enabled"] is False
    saved = ConfigStore(tmp_path).user()["platform_toolsets"]
    assert {"video", "kanban", "personal", "mcp-notes"} <= set(saved["cli"])
    assert "terminal" not in saved["cli"]
    assert saved["discord"] == ["discord"]
    assert backend.ok("tools.enable", {"name": "discord_admin", "enabled": True})["enabled"]
    updated = ConfigStore(tmp_path).user()["platform_toolsets"]
    assert {"discord_admin", "discord"} <= set(updated["discord"])
    assert saved["cli"] == updated["cli"]


def test_speech_switch_owns_its_setting_and_leaves_platforms_alone(backend: Client, tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "platform_toolsets:\n  cli: []\nstt:\n  enabled: 'off'\n  provider: local\n"
    )
    rows = {row["name"]: row for row in backend.ok("tools.list")["toolsets"]}
    assert rows["stt"]["enabled"] is False
    assert backend.ok("tools.enable", {"name": "stt", "enabled": True})["enabled"]
    saved = ConfigStore(tmp_path).user()
    assert saved["stt"] == {"enabled": True, "provider": "local"}
    assert saved["platform_toolsets"] == {"cli": []}


def test_user_edits_locked_skill_and_agent_respects_its_directory_lock(backend: Client, tmp_path: Path) -> None:
    import json

    from hermes.core.home import Home
    from hermes.tools.knowledge.skills.manage import skill_manage
    from hermes.tools.registry.types import ConversationState, ToolContext

    file = tmp_path / "skills" / "sunrise" / "SKILL.md"
    file.parent.mkdir(parents=True)
    old = "---\nname: travel-log\ndescription: Keep a travel log\n---\nWrite about your trip.\n"
    file.write_text(old)
    name = {"name": "travel-log"}
    locked = backend.ok("skills.lock", {**name, "locked": True})
    assert locked["locked"] and locked["content"] == old
    record = json.loads((file.parent.parent / ".usage.json").read_text())
    assert record["sunrise"]["locked"] is True
    context = ToolContext(home=Home.at(tmp_path), cwd=tmp_path, environ={},
                          config=ConfigStore(tmp_path).load(lookup=lambda _name: None),
                          session_id="skill-test", platform="cli", state=ConversationState())
    op = {**name, "action": "edit", "content": old + "Agent edit.\n"}
    assert not json.loads(skill_manage(op, context))["success"]
    assert file.read_text() == old

    edited = backend.ok("skills.edit", {**name, "revision": locked["revision"], "content": old + "User edit.\n"})
    assert edited["revision"] != locked["revision"] and edited["locked"]
    assert file.read_text() == old + "User edit.\n"
    assert not backend.ok("skills.lock", {**name, "locked": False})["locked"]
    assert json.loads(skill_manage(op, context))["success"]
    assert file.read_text() == op["content"]


def test_stale_or_malformed_skill_edit_and_damaged_sidecar_leave_data_intact(backend: Client, tmp_path: Path) -> None:
    file = tmp_path / "skills" / "trip" / "SKILL.md"
    file.parent.mkdir(parents=True)
    body = "---\nname: trip\ndescription: Keep a travel log\n---\nWrite about your trip.\n"
    file.write_text(body)
    view = backend.ok("skills.view", {"name": "trip"})
    params = {"name": "trip", "revision": view["revision"]}
    assert backend.fails("skills.edit", {**params, "content": "no manifest"}) == "invalid_params"
    assert file.read_text() == body
    file.write_text(body + "External edit.\n")
    assert backend.fails("skills.edit", {**params, "content": body}) == "conflict"
    assert file.read_text() == body + "External edit.\n"
    usage = tmp_path / "skills" / ".usage.json"
    usage.write_text('{"trip": {"locked": true')
    assert backend.fails("skills.lock", {"name": "trip", "locked": False}) == "internal"
    assert usage.read_text() == '{"trip": {"locked": true'


def test_bulk_skills_check_entire_selection_and_keep_manual(backend: Client, tmp_path: Path) -> None:
    local = tmp_path / "skills"
    for name in ("weather", "notes", "hermes-agent"):
        folder = local / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\nBody.\n")
    sidecar = local / ".usage.json"
    sidecar.write_text('{"weather":{"locked":true,"use_count":2,"view_count":1,"patch_count":4}}')
    rows = {row["name"]: row for row in backend.ok("skills.list")["skills"]}
    assert rows["hermes-agent"]["essential"] and rows["notes"]["usage"] == 0
    assert rows["weather"]["usage"] == 7 and rows["weather"]["locked"]
    file = tmp_path / "config.yaml"
    file.write_text("skills:\n  disabled: [external]\n")
    args = {"names": ["weather", "notes"], "enabled": False}
    assert backend.fails("skills.set_enabled", {**args, "names": ["weather", "missing"]}) == "not_found"
    assert backend.fails("skills.set_enabled", {**args, "names": ["notes", "hermes-agent"]}) == "invalid_params"
    assert ConfigStore(tmp_path).user()["skills"]["disabled"] == ["external"]
    changed = backend.ok("skills.set_enabled", args)
    assert not any(item["enabled"] for item in changed["skills"] if item["name"] in args["names"])
    assert ConfigStore(tmp_path).user()["skills"]["disabled"] == ["external", "notes", "weather"]
    backend.ok("skills.set_enabled", {**args, "enabled": True})
    assert ConfigStore(tmp_path).user()["skills"]["disabled"] == ["external"]
    sidecar.write_text('{"weather":')
    assert all(row["usage"] is None for row in backend.ok("skills.list")["skills"])


def test_bulk_toolsets_keep_custom_entries_and_platform_scopes(backend: Client, tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    data = "platform_toolsets:\n  cli: [kanban, terminal, private]\n  discord: [discord]\nstt: {provider: local}\n"
    path.write_text(data)
    bad = {"names": ["terminal", "missing"], "enabled": False}
    assert backend.fails("tools.set_enabled", bad) == "not_found"
    assert path.read_text() == data
    args = {"names": ["terminal", "kanban", "stt", "discord"], "enabled": False}
    result = backend.ok("tools.set_enabled", args)
    assert not any(row["enabled"] for row in result["toolsets"] if row["name"] in args["names"])
    config = ConfigStore(tmp_path).user()
    assert "private" in config["platform_toolsets"]["cli"] and "discord" not in config["platform_toolsets"]["discord"]
    assert config["stt"] == {"enabled": False, "provider": "local"}
    backend.ok("tools.set_enabled", {**args, "enabled": True})
    restored = ConfigStore(tmp_path).user()
    assert set(restored["platform_toolsets"]["cli"]) >= {"private", "kanban", "terminal"}
    assert "discord" in restored["platform_toolsets"]["discord"] and restored["stt"]["enabled"]
