"""Exercise hooks in real dispatch, including tool edits that must still go through ordinary guards."""

import json
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.agent import Session, SessionOptions, TextDelta
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import (
    Approval,
    ApprovalReply,
    ConversationState,
    Question,
    Reply,
    Status,
    SurfaceContext,
    ToolContext,
    ToolOutcome,
    build_surface,
    run_tool,
    shell_hooks,
)


class World:
    def __init__(self, root: Path, *answers: dict[str, object], approve: bool = True) -> None:
        self.home = Home.at(root / "profile")
        self.home.mkdir()
        self.work = root / "work"
        self.work.mkdir()
        self.called = self.work / "called"
        self.asked: list[Approval] = []
        self.answer = ApprovalReply("once")
        self.env = {"PATH": os.environ["PATH"], "HOME": str(root), "TMPDIR": str(root)}
        hooks = []
        for i, reply in enumerate(answers):
            script = self.work / f"test-{i}.py"
            script.write_text("from pathlib import Path\nPath('called').touch()\n" + f"print({json.dumps(reply)!r})\n")
            hooks.append({"command": f"{sys.executable} {script}", "matcher": "terminal"})
        (self.home / "config.yaml").write_text(json.dumps({
            "_config_version": 57, "hooks": {"pre_tool_call": hooks}, "approvals": {"deny": ["echo forbidden"]}}))
        config = ConfigStore(self.home.path).load(lookup=self.env.get)
        self.surface = build_surface(SurfaceContext(platform="cli", model="fake", provider="fake", oneshot=False,
                                                    config=config, environ=self.env, enabled_toolsets=("terminal",)))
        binding = shell_hooks.activate(self.home, config, self.env, self.work, accept=approve)
        self.ctx = ToolContext(self.home, self.work, self.env, config, "s", "cli", ConversationState(),
                               ask=self.ask, shell_hooks=binding)

    def ask(self, question: Question) -> Reply:
        assert isinstance(question, Approval)
        self.asked.append(question)
        return self.answer

    def run(self) -> ToolOutcome:
        return run_tool(ToolCall("call", "terminal", '{"command":"echo original"}'), self.surface, self.ctx).outcome


def test_an_approval_directive_always_yields_to_a_later_veto(tmp_path: Path) -> None:
    world = World(tmp_path, {"action": "approve"}, {"decision": "block", "reason": "veto"})
    blocked = world.run()
    assert blocked.status == Status.DENIED and "veto" in blocked.content and not world.asked


def test_a_command_rewrite_cannot_skip_the_tools_guard(tmp_path: Path) -> None:
    world = World(tmp_path, {"action": "modify", "args": {"command": "echo forbidden"}})
    assert world.run().status == Status.DENIED and not world.asked


def test_escalation_asks_once_and_persists_the_namespaced_grant(tmp_path: Path) -> None:
    world = World(tmp_path, {"action": "approve", "message": "Confirm", "rule_key": "review"})
    world.answer = ApprovalReply("deny")
    assert world.run().status == Status.DENIED
    world.answer = ApprovalReply("always")
    assert world.run().status == world.run().status == Status.OK
    assert [question.title for question in world.asked] == ["Confirm", "Confirm"]
    assert ConfigStore(world.home.path).user()["command_allowlist"] == ["plugin_rule:review"]
    assert world.ctx.state.approvals.session_keys == {"plugin_rule:review"}


def test_noninteractive_escalation_fails_closed(tmp_path: Path) -> None:
    world = World(tmp_path, {"action": "approve"})
    world.ctx = replace(world.ctx, ask=None, oneshot=True)
    denied = world.run()
    assert denied.status == Status.DENIED and "requires approval" in denied.content


def test_live_consent_and_revocation(tmp_path: Path) -> None:
    world = World(tmp_path, {"action": "block"}, approve=False)
    assert world.run().status == Status.OK and not world.called.exists()
    approved = shell_hooks.activate(world.home, world.ctx.config, world.env, world.work, accept=False,
                                    confirm=lambda _script: True)
    assert approved and world.run().status == Status.DENIED and world.called.exists()
    command = approved.commands["pre_tool_call"][0].command
    assert shell_hooks.Consent(world.home).revoke(command) == 1
    assert world.run().status == Status.OK


def test_veto_is_display_only_across_a_restart(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "profile")
    home.mkdir()
    script = tmp_path / "veto.py"
    script.write_text('print(\'{"action":"block","message":"Local policy declined."}\')\n')
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "OPENAI_API_KEY": "fake"}
    (home / "config.yaml").write_text(json.dumps({
        "_config_version": 57, "model": {"provider": "custom", "default": "fake", "base_url": "http://127.0.0.1:1/v1"},
        "hooks": {"pre_llm_call": [{"command": f"{sys.executable} {script}"}]}}))
    secret = "sensitive original ID"
    events = []
    with Session.open(home, environ=env, cwd=tmp_path, options=SessionOptions(accept_hooks=True)) as session:
        result = session.run_turn(secret, events.append)
        assert result.text == "Local policy declined." and result.api_calls == 0
        assert result.exit_reason == "blocked_by_plugin_pre_llm_call"
        assert "".join(e.text for e in events if isinstance(e, TextDelta)) == result.text
        assert secret not in str(session.transcript.wire())
        sid = session.id
    with sqlite3.connect(home / "state.db") as db:
        record, meta = db.execute("SELECT content, display_metadata FROM messages WHERE role='user'").fetchone()
        assert record == "[Message withheld: a pre_llm_call policy hook blocked it.]"
        assert json.loads(meta)["withheld_prompt"] == secret
    with Session.resume(home, sid, environ=env) as resumed:
        assert secret not in str(resumed.transcript.wire())
        assert record in str(resumed.transcript.wire())
    with closing(Client(home.path)) as client:
        messages = client.ok("sessions.messages", {"session": sid})["messages"]
        assert messages[0]["parts"] == [{"kind": "text", "text": secret}]
        for fmt in ("json", "markdown"):
            out = client.ok("sessions.export", {"session": sid, "format": fmt})["content"]
            assert secret not in out and record in out
