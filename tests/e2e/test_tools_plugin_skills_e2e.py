"""A plugin's skills reach a real conversation as `main` registers them (`register_skill`): `<plugin>:<skill>`
under "plugin" in the system prompt's index and skills_list, served by skill_view with the bundle banner,
never copied into the profile's skills tree."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")


def _skill(folder: Path, name: str, body: str, extra: str = "") -> None:
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: The {name} skill of the plugin.\n{extra}---\n\n"
                                     f"{body}\n")


@pytest.mark.platforms("posix")
def test_a_plugins_skills_are_listed_and_served(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    plugin = home / "plugins" / "kit"
    _skill(plugin / "skills" / "render", "render", "Render the scene with care.")
    (plugin / "skills" / "render" / "references").mkdir()
    (plugin / "skills" / "render" / "references" / "notes.md").write_text("a reference\n")
    _skill(plugin / "skills" / "export", "export", "Export the scene.")
    _skill(plugin / "skills" / "nowhere", "nowhere", "Never offered.", "platforms: [nonexistent-os]\n")
    (plugin / "plugin.toml").write_text('[plugin]\nid = "kit"\nname = "kit"\nversion = "1"\napi = 1\n'
                                        'skills = "skills"\n')
    work.mkdir()
    steps = [{"tool_calls": [{"name": "skill_view", "arguments": {"name": "kit:render"}},
                             {"name": "skill_view", "arguments": {"name": "plugin:kit:render",
                                                                  "file_path": "references/notes.md"}},
                             {"name": "skill_view", "arguments": {"name": "kit:missing"}},
                             {"name": "skills_list", "arguments": {}}]},
             {"text": "Done."}]
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            "plugins:\n  enabled: [kit]\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), "-z", "Use the kit."], cwd=work, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=180, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    system = bodies[0]["messages"][0]["content"]
    assert "  plugin:\n    - kit:export: The export skill of the plugin.\n    - kit:render:" in system, system[-3000:]
    assert "kit:nowhere" not in system
    view, linked, missing, listed = (json.loads(m["content"]) for m in bodies[-1]["messages"]
                                     if m.get("role") == "tool")
    assert view["success"] and view["name"] == "kit:render"
    assert view["content"].startswith("[Bundle context: This skill is part of the 'kit' plugin.\n"
                                      "Sibling skills: export, nowhere.")
    assert "Render the scene with care." in view["content"] and view["linked_files"] == {
        "references": ["references/notes.md"]}
    assert linked["content"] == "a reference\n", linked
    assert missing["success"] is False and missing["error"] == "Skill 'missing' not found in plugin 'kit'."
    assert {"name": "kit:render", "description": "The render skill of the plugin.", "category": "plugin"} in \
        listed["skills"]
    assert not (home / "skills" / "kit").exists() and not list((home / "skills").rglob("render"))
