"""A skill may ask the person for a key. The model gets only the readiness result."""

import json
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import OpenQuestion, Session
from hermes.core.config.env import EnvFile
from hermes.model.cancel import Stop
from hermes.tools import Secret, SecretReply

VIEW = {"tool_calls": [{"name": "skill_view", "arguments": {"name": "demo-keyed"}}]}
MANIFEST = """---
name: demo-keyed
description: Demo
required_environment_variables:
  - name: DEMO_API_KEY
    prompt: Enter demo key
    help: Demo account settings
  - name: OPTIONAL_KEY
    optional: true
---

Use the demo.
"""


@pytest.mark.parametrize("answer", ["synthetic-value-$test", None, ""])
def test_key_is_local_and_skip_keeps_the_requirement(tmp_path: Path, answer: str | None) -> None:
    questions = []
    events = []

    def ask(opened: OpenQuestion) -> None:
        questions.append(opened.question)
        opened.answer(SecretReply(answer))

    with provider(tmp_path, [VIEW, {"text": "done"}]) as (home, env, log):
        folder = home.path / "skills/demo-keyed"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(MANIFEST)
        with Session.open(home, environ=env, cwd=tmp_path, ask=ask) as session:
            assert session.run_turn("load demo", events.append).text == "done"
            rows = session.transcript.messages
        assert questions == [Secret("DEMO_API_KEY", "Enter demo key\nDemo account settings")]
        result = json.loads(bodies(log)[-1]["messages"][-1]["content"])
        assert result["setup_skipped"] is (not answer)
        assert result["setup_needed"] is (not answer)
        assert result["missing_required_environment_variables"] == ([] if answer else ["DEMO_API_KEY"])
        path = home.path / ".env"
        if answer:
            assert answer not in repr((events, rows, SecretReply(answer), env))
            assert answer not in log.read_text()
            assert EnvFile.parse(path.read_bytes()).get("DEMO_API_KEY") == answer
            assert path.stat().st_mode & 0o077 == 0
        else:
            assert not path.exists()


def test_key_supplied_during_the_prompt_wins_without_a_second_prompt(tmp_path: Path) -> None:
    from hermes.core.config.store import ConfigStore

    asked = []
    with provider(tmp_path, [VIEW, {"text": "first"}, VIEW, {"text": "second"}]) as (home, env, log):
        folder = home.path / "skills/demo-keyed"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(MANIFEST)
        store = ConfigStore(home.path)

        def ask(opened: OpenQuestion) -> None:
            asked.append(opened.question)
            store.set_secret("DEMO_API_KEY", "other-session-token")
            opened.answer(SecretReply("late-token"))

        with Session.open(home, environ=env, cwd=tmp_path, ask=ask) as session:
            assert session.run_turn("first").text == "first"
            assert session.run_turn("again").text == "second"
        assert len(asked) == 1
        assert store.env().get("DEMO_API_KEY") == "other-session-token"
        assert "other-session-token" not in log.read_text() and "late-token" not in log.read_text()


@pytest.mark.parametrize(("platform", "name"), [
    ("telegram", "DEMO_API_KEY"), ("cli", "HERMES_YOLO_MODE"), ("desktop", "ld_preload"),
    ("tui", "GIT_CONFIG_COUNT"), ("desktop", "UNREADABLE"), ("cli", "CANCELLED"),
])
def test_unavailable_setup_never_prompts(tmp_path: Path, platform: str, name: str) -> None:
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills.settings import SkillSettings
    from hermes.tools.knowledge.skills.view import readiness
    from hermes.tools.registry.types import ConversationState, ToolContext

    home = Home.at(tmp_path)
    ctx = ToolContext(home, tmp_path, {}, Config({}), "session", platform, ConversationState(),
                      ask=lambda _: pytest.fail("unsafe secret request"))
    path = tmp_path / ".env"
    if name == "UNREADABLE":
        path.mkdir()
    if name == "CANCELLED":
        ctx.cancel.set(Stop("stop"))
    settings = SkillSettings.parse(home, ctx.config, {})
    fields, extra = readiness({"required_environment_variables": [name]}, settings, ctx)
    assert fields["missing_required_environment_variables"] == [name]
    assert fields["setup_needed"] and not path.is_file()
    assert ("gateway_setup_hint" in extra) == (platform == "telegram")
