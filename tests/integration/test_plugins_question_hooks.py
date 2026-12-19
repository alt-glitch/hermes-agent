"""`question.open` / `question.close` (API 1.6): every wait on a person reaches a plugin, the answer never does;
`stream.start` (1.6) marks each shown model call.

`main` fired `on_human_input_request` / `on_human_input_resolved` wherever the agent blocked for a person
(approval/human_input_hooks.py, #132333) and `on_session_prompt` / `_settled` for a gateway session's prompts; its
mobile connector pings the phone from them. Here one conversation asks a clarify (answered), a skill's secret (the
typed value must not reach the plugin) and a clarify no surface can show (undelivered); a recording plugin sees one
open and one close per question, in order, with the text the person read.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from hermes_plugin import ManifestError, parse_manifest
from tests.integration.own_store import own_store
from tests.integration.test_agent_session import provider
from tests.integration.test_tools_browser_exec import CHROME, LEAN, RUNTIME
from tests.integration.test_tools_browser_vault import PAGES

from hermes.agent import OpenQuestion, Session
from hermes.plugins.runtime.shared import SHARED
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


@pytest.fixture(autouse=True)
def _plugins_closed() -> Iterator[None]:
    yield
    SHARED.close_all()   # what the process's exit does: the hooks' worker delivers what is queued and stops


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


@pytest.fixture
def site() -> Iterator[str]:
    """A page asking for a one-time code (the browser vault's test page), served on loopback."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = PAGES["/otp"]
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium here")
def test_a_browser_code_prompt_says_what_it_asks_and_for_which_site(tmp_path: Path, site: str) -> None:
    """A real turn opens a page asking for a one-time code and has the browser vault ask the person: the plugin is
    told it is a one-time code for that page's host (what the mobile connector words as main's `vault.code`)."""
    code = f"new_tab({site + '/otp'!r})\nwait_for_load()\nprint('ok')"
    steps = [{"tool_calls": [{"name": "browser_exec", "arguments": {"code": code}}]},
             {"tool_calls": [{"name": "browser_vault", "arguments": {"action": "enter_code"}}]}, {"text": "done"}]
    config = "plugins:\n  enabled: [watcher]\n" + LEAN.replace("browser:\n", "browser:\n  allow_private_urls: true\n")
    with provider(tmp_path, steps, config) as (home, env, _log):
        _home(home.path)
        env["HERMES_RUNTIME_DIR"] = str(own_store(tmp_path, "chromium", RUNTIME / "chromium-1254"))
        with Session.open(home, environ=env, cwd=tmp_path, ask=lambda opened: opened.answer(SecretReply("123456")),
                          session_id="s-code") as session:
            assert session.run_turn("Enter the code.", lambda _event: None).text == "done"
        text = (home.path / "plugin-data" / "watcher" / "seen.jsonl").read_text()
    (opened,) = [row for row in map(json.loads, text.splitlines()) if row["event"] == "QuestionOpen"]
    host = site.split("://", 1)[1]
    assert (opened["kind"], opened["purpose"], opened["site"], opened["name"]) == (
        "secret", "one_time_code", host, f"one-time code for {host}")
    assert "123456" not in text


@pytest.mark.parametrize("api", ["1.0", "1.5"])
def test_the_events_need_api_1_6(api: str) -> None:
    with pytest.raises(ManifestError, match=r'requires api = "1\.6"'):
        parse_manifest(PLUGIN.format(api=api))
    assert parse_manifest(PLUGIN.format(api="1.6")).hooks[0].event == "question.open"
