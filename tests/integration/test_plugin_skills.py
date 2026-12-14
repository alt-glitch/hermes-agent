"""An enabled plugin contributes immutable, namespaced skills to the same catalog as local skills."""

import json
import os
from pathlib import Path

from tests.e2e import fake_provider
from tests.integration.test_plugins_tern import bodies, hermes
from tests.integration.test_project_skills import run, skill
from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.cron import skills
from hermes.cron.prompt import Skill
from hermes.plugins import profile_skill_dirs
from hermes.tools.knowledge.skills.tools import skill_view, skills_list
from hermes.tools.registry.types import ConversationState, ToolContext


def package(home: Path) -> Path:
    plugin = home / "plugins" / "trail"
    folder = skill(plugin, "map", "Plugin route instructions")
    skill(plugin, "camp", "Choose a campsite")
    (folder / "references").mkdir()
    (folder / "references" / "trail.md").write_text("Stay on marked paths.")
    (plugin / "plugin.toml").write_text(
        '[plugin]\nid="trail"\nname="Trail"\napi=1\nversion="1.0"\nskills="skills"\n')
    (plugin / "__init__.py").write_text('raise AssertionError("Cataloging a plugin must not execute it")\n')
    (home / "config.yaml").write_text("plugins:\n  enabled: [trail]\n")
    skill(home, "map", "Local route instructions")
    return folder


def test_namespaced_list_view_file_and_cron_loader(tmp_path: Path) -> None:
    folder = package(tmp_path)
    home = Home.at(tmp_path)
    config = ConfigStore(tmp_path).load(lookup={}.get)
    outside = skill(tmp_path / "another", "stolen", "Outside the plugin")
    if os.name != "nt":
        (folder.parent / "leak").symlink_to(outside, target_is_directory=True)
        (folder / "references" / "leak").symlink_to(outside / "SKILL.md")
    dirs = profile_skill_dirs(home, config, {}, tmp_path)
    ctx = ToolContext(home=home, cwd=tmp_path, environ={}, config=config, session_id="hello",
                      platform="cli", state=ConversationState(), plugin_skills=dirs)
    rows = json.loads(skills_list({"category": "plugin"}, ctx))["skills"]
    assert [r["name"] for r in rows] == ["trail:camp", "trail:map"]
    assert "Local route" in json.loads(skill_view({"name": "map"}, ctx))["content"]
    result = json.loads(skill_view({"name": "plugin:trail:map"}, ctx))
    assert result["name"] == "trail:map" and result["skill_dir"] == str(folder)
    assert "Plugin route" in result["content"] and "trail:camp" in result["content"]
    assert not json.loads(skill_view({"name": "camp"}, ctx))["success"]
    assert not json.loads(skill_view({"name": "trail:map", "file_path": "references/leak"}, ctx))["success"]
    data = json.loads(skill_view({"name": "trail:map", "file_path": "references/trail.md"}, ctx))
    assert data["success"] and "marked paths" in data["content"]
    scheduled = skills.loader(home, config, {}, "walk")("trail:map")
    assert isinstance(scheduled, Skill) and "Plugin route" in scheduled.content
    listed = run(tmp_path, tmp_path, "list")
    # main's `hermes skills list` reads the skill catalog only (hermes_cli/skills_hub.py do_list): no plugin rows
    assert listed.returncode == 0 and "Installed Skills" in listed.stdout and "trail:" not in listed.stdout


def test_live_profile_switches_keep_plugin_skills_read_only(tmp_path: Path) -> None:
    folder = package(tmp_path)
    client = Client(tmp_path)
    name = {"name": "trail:map"}

    def rows():
        return {row["name"]: row for row in client.ok("skills.list")["skills"]}

    try:
        row = rows()["trail:map"]
        assert row["source"] == row["category"] == "plugin" and row["locked"]
        assert row["command"] == "/trail-map"
        current = client.ok("skills.view", name)
        assert current["content"] == (folder / "SKILL.md").read_text()
        edit = {**name, "revision": current["revision"], "content": "altered"}
        assert client.fails("skills.edit", edit) == "invalid_params"
        assert client.fails("skills.lock", {**name, "locked": False}) == "invalid_params"
        assert not client.ok("skills.enable", {**name, "enabled": False})["enabled"]
        assert rows()["map"]["enabled"] and not rows()["trail:map"]["enabled"]
        assert client.ok("skills.enable", {**name, "enabled": True})["enabled"]
        item = client.ok("plugins.list")["plugins"][0]
        client.ok("plugins.enable", {"plugin": "trail", "enabled": False, "revision": item["revision"]})
        assert set(rows()) == {"map"}
        assert client.fails("skills.view", name) == "not_found"
        assert current["content"] == (folder / "SKILL.md").read_text()
    finally:
        client.close()


def test_agent_sees_qualified_skill_in_prompt_and_reads_from_plugin(tmp_path: Path) -> None:
    package(tmp_path)
    log = tmp_path / "requests.jsonl"
    steps = [{"tool_calls": [{"name": "skill_view", "arguments": {"name": "trail:map"}}]}, {"text": "Loaded."}]
    server = fake_provider.serve(steps, log)
    try:
        with (tmp_path / "config.yaml").open("a") as config:
            config.write("model:\n  provider: custom\n  default: fake-model\n"
                         f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        done = hermes(tmp_path, "-z", "Use the trail map.", cwd=tmp_path,
                      HERMES_BUNDLED_SKILLS=str(tmp_path / "empty"))
        assert done.returncode == 0, done.stderr
        calls = [row for row in bodies(log) if row.get("tools")]
        assert "trail:map" in calls[0]["messages"][0]["content"]
        reply = next(m for m in calls[1]["messages"] if m["role"] == "tool")
        assert "Plugin route instructions" in reply["content"]
    finally:
        server.shutdown()
        server.server_close()
