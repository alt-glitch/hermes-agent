"""`question.open` / `question.close` (API 1.6): every wait on a person reaches a plugin, the answer never does;
`stream.start` (1.6) marks each shown model call.

`main` fired `on_human_input_request` / `on_human_input_resolved` wherever the agent blocked for a person
(approval/human_input_hooks.py, #132333) and `on_session_prompt` / `_settled` for a gateway session's prompts; its
mobile connector pings the phone from them. Here one conversation asks a clarify (answered), a skill's secret (the
typed value must not reach the plugin) and a clarify no surface can show (undelivered); a recording plugin sees one
open and one close per question, in order, with the text the person read.
"""

import json
from pathlib import Path

import pytest
from hermes_plugin import ManifestError, parse_manifest
from tests.integration.test_agent_session import provider

from hermes.agent import OpenQuestion, Session
from hermes.tools import Clarify, ClarifyReply, SecretReply

PLUGIN = """[plugin]
id = "watcher"
name = "Watcher"
api = "{api}"
version = "1.0"

[[hook]]
event = "question.open"
handler = "watch:seen"

[[hook]]
event = "question.close"
handler = "watch:seen"

[[hook]]
event = "stream.start"
handler = "watch:seen"
"""
CODE = """import dataclasses, json


def seen(event, plugin):
    with open(plugin.data_dir / "seen.jsonl", "a") as log:
        log.write(json.dumps({"event": type(event).__name__, **dataclasses.asdict(event)}) + "\\n")
"""
SKILL = """---
name: demo-keyed
description: Demo
required_environment_variables:
  - name: DEMO_API_KEY
    prompt: Enter demo key
---

Use the demo.
"""
CLARIFY = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which colour?", "choices": ["red", "blue"]}, {"question": "Why?"}]}}]}
VIEW = {"tool_calls": [{"name": "skill_view", "arguments": {"name": "demo-keyed"}}]}
TYPED = "typed-value-never-shared"


def _home(home: Path) -> None:
    folder = home / "plugins" / "watcher"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(PLUGIN.format(api="1.6"))
    (folder / "watch.py").write_text(CODE)
    (home / "skills" / "demo-keyed").mkdir(parents=True)
    (home / "skills" / "demo-keyed" / "SKILL.md").write_text(SKILL)


def test_each_wait_on_a_person_opens_and_closes_once(tmp_path: Path) -> None:
    def ask(opened: OpenQuestion) -> None:
        match opened.question:
            case Clarify(questions=questions) if questions[0].question == "Which colour?":
                opened.answer(ClarifyReply({"q0": "blue", "q1": None}))
            case Clarify():
                raise RuntimeError("no surface")
            case _:
                opened.answer(SecretReply(TYPED))

    third = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [{"question": "Anything else?"}]}}]}
    steps = [CLARIFY, VIEW, third, {"text": "done"}]
    with provider(tmp_path, steps, "plugins:\n  enabled: [watcher]\n") as (home, env, _log):
        _home(home.path)
        with Session.open(home, environ=env, cwd=tmp_path, ask=ask, session_id="s-1") as session:
            assert session.run_turn("go", lambda _event: None).text == "done"
        text = (home.path / "plugin-data" / "watcher" / "seen.jsonl").read_text()
    rows = [json.loads(line) for line in text.splitlines()]
    # Each of the four model calls is shown as it streams (main's on_stream_start), before its tool asks.
    assert [row for row in rows if row["event"] == "StreamStart"] == [{"event": "StreamStart", "session_id": "s-1"}] * 4
    seen = [row for row in rows if row["event"] != "StreamStart"]
    ids = [row["question_id"] for row in seen]
    assert [(row["event"], row["kind"]) for row in seen] == [
        ("QuestionOpen", "clarify"), ("QuestionClose", "clarify"), ("QuestionOpen", "secret"),
        ("QuestionClose", "secret"), ("QuestionOpen", "clarify"), ("QuestionClose", "clarify")]
    assert ids[0] == ids[1] != ids[2] == ids[3] != ids[4] == ids[5]
    assert {row["session_id"] for row in seen} == {"s-1"}
    assert seen[0]["prompt"] == "Which colour?" and [q["question"] for q in seen[0]["questions"]] == [
        "Which colour?", "Why?"]
    assert seen[0]["questions"][0]["choices"] == ["red (Recommended)", "blue"]
    assert (seen[2]["name"], seen[2]["prompt"], seen[2]["questions"], seen[2]["purpose"], seen[2]["site"]) == (
        "DEMO_API_KEY", "Enter demo key", [], "credential", "")
    assert [(row["purpose"], row["site"]) for row in (seen[0], seen[4])] == [("", "")] * 2   # a clarify has neither
    assert [row["outcome"] for row in seen[1::2]] == ["answered", "answered", "undelivered"]
    assert TYPED not in text


@pytest.mark.parametrize("api", ["1.0", "1.5"])
def test_the_events_need_api_1_6(api: str) -> None:
    with pytest.raises(ManifestError, match=r'requires api = "1\.6"'):
        parse_manifest(PLUGIN.format(api=api))
    assert parse_manifest(PLUGIN.format(api="1.6")).hooks[0].event == "question.open"
