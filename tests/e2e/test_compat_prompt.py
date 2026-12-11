"""What a real home's skills do to the system prompt, end to end: the real `hermes -z` against the scripted
provider, on a home with the skill shapes found in long-lived homes (synthetic copies, invented text)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")
SKILL = "---\nname: {name}\ndescription: {desc}\nmetadata:\n  hermes:\n    {key}: [{toolset}]\n---\nBody.\n"


def test_a_fallback_skill_is_hidden_while_its_toolset_is_served(tmp_path: Path) -> None:
    """A real home carries a search skill marked `fallback_for_toolsets: [web]`. `main` leaves it out of the
    skills index whenever the web toolset is served; the index here keyed the condition on tool names
    (`web_search`), never `web`, so it listed it. A `requires_toolsets: [web]` skill shows for the same reason."""
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    for name, key in (("invented-fallback", "fallback_for_toolsets"), ("invented-needs-web", "requires_toolsets")):
        folder = home / "skills" / "research" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(SKILL.format(name=name, desc=f"{name} skill.", key=key, toolset="web"))
    work.mkdir()
    server = fake_provider.serve([{"text": "ok"}], log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\nFIRECRAWL_API_KEY=fc-invented\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        done = subprocess.run([str(HERMES), "-z", "hi"], cwd=work, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    body = next(b for b in bodies if b.get("tools"))
    assert any(t["function"]["name"] == "web_search" for t in body["tools"])
    system = body["messages"][0]["content"]
    assert "invented-needs-web" in system
    assert "invented-fallback" not in system


def test_a_skill_whose_frontmatter_is_not_strict_yaml_is_still_offered(tmp_path: Path) -> None:
    """A hand-written skill on a real home has an unquoted `: ` in its description, which strict YAML
    refuses. `main` reads such frontmatter line by line and offers the skill; this build skipped it, and
    printed the parse error into a one-shot's stderr."""
    home = tmp_path / "home"
    folder = home / "skills" / "invented-colon"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: invented-colon\ndescription: Drives a thing. Complements "
                                     "other-skill: for the rest\n---\nBody.\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="200")
    done = subprocess.run([str(HERMES), "skills", "list"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    assert "invented-colon" in done.stdout
    assert "invalid YAML" not in done.stderr
