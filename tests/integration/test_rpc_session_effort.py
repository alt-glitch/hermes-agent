"""A reasoning choice belongs to one conversation and its provider/model pair."""

import json
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.integration.test_rpc_session_actions import ROOT, TIP, _chat
from tests.integration.test_rpc_settings import Client

from hermes.store.sessions import STABLE_PROMPT_CHARS, open_state, stable_prompt


def _seed(home: Path) -> bytes:
    config = (b"model:\n  provider: custom\n  default: local-model\n  reasoning_effort: medium\n"
              b"  api_key: test\n  base_url: http://127.0.0.1:9/v1\nagent:\n  reasoning_effort: false\n")
    (home / "config.yaml").write_bytes(config)
    with closing(open_state(home)) as db:
        db.write(_chat)
        db.write(lambda conn: conn.execute("UPDATE sessions SET model='local-model', billing_provider='custom', "
                                           "model_config=? WHERE id='continued'", (json.dumps({"other": [1, 2]}),)))
    return config


def test_effort_tracks_the_model_across_resume_and_compression(tmp_path: Path) -> None:
    config = _seed(tmp_path)
    with closing(Client(tmp_path)) as client:
        assert client.ok("sessions.update", {**ROOT, "reasoning": "none"})["reasoning"] == "none"
        assert client.ok("session.info", TIP)["reasoning"] == "none"
        assert client.ok("sessions.update", {**TIP, "reasoning": "high"})["reasoning"] == "high"
        assert client.ok("session.info", ROOT)["reasoning"] == "high"
    with closing(Client(tmp_path)) as client:
        assert client.ok("sessions.get", ROOT)["reasoning"] == "high"
        assert client.ok("session.info", ROOT)["reasoning"] == "high"
        model = {"provider": "custom", "model": "another-model"}
        assert client.ok("sessions.update", {**ROOT, "model": model})["reasoning"] is None
        assert client.ok("session.info", ROOT)["reasoning"] == "medium"
        assert client.ok("sessions.update", {**ROOT, "reasoning": "low"})["reasoning"] == "low"
        other = {**model, "provider": "openai-codex"}
        assert client.ok("sessions.update", {**TIP, "model": other})["reasoning"] is None
        assert client.ok("sessions.update", {**ROOT, "model": model, "reasoning": "high"})["reasoning"] == "high"
        assert client.ok("sessions.update", {**ROOT, "reasoning": "inherit"})["reasoning"] is None
        assert client.ok("session.info", ROOT)["reasoning"] == "medium"
    with closing(open_state(tmp_path)) as db:
        value, prompt = db.read(lambda conn: conn.execute(
            "SELECT s.model_config, COALESCE(s.system_prompt, p.prompt) FROM sessions s"
            " LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash WHERE s.id='continued'").fetchone())
    # No reasoning key is left; the keys besides stay, and the model switch's rebuilt prompt records its stable head
    # (harness 14d: a resumed conversation keeps the cache breakpoint of the prompt it was pinned with).
    stored = json.loads(value)
    assert stored == {"other": [1, 2], **stable_prompt(prompt, stored[STABLE_PROMPT_CHARS])}
    assert 0 < stored[STABLE_PROMPT_CHARS] < len(prompt)
    assert (tmp_path / "config.yaml").read_bytes() == config


def test_invalid_or_unsupported_effort_cannot_partially_apply_a_model_change(tmp_path: Path) -> None:
    _seed(tmp_path)
    with closing(Client(tmp_path)) as client:
        before = client.ok("sessions.get", ROOT)
        for model, level in (("gpt-5.2", "bogus"), ("gpt-5.2", "max"), ("gpt-5.2", "")):
            change = {"model": {"provider": "openai-codex", "model": model}, "reasoning": level}
            error = client.call("sessions.update", {**ROOT, "title": "never applied", **change})["error"]
            assert error["data"]["path"] == "$.reasoning"
            assert client.ok("sessions.get", ROOT) == before
            rejected = client.call("session.info", {"session": "new-chat", "create": change})["error"]
            assert rejected["data"]["path"] == "$.create.reasoning"
        info = client.ok("session.info", {"session": "fresh", "create": {"reasoning": "low"}})
        assert info["reasoning"] == "low" and "low" in info["reasoning_levels"]


def test_next_turn_uses_the_new_effort_without_closing_the_live_turn(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    started, release = threading.Event(), threading.Event()
    original = fake_provider.Script.next_step

    def hold(script: fake_provider.Script, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        step, number = original(script, body)
        if number == 1:
            started.set()
            assert release.wait(30)
        return step, number

    monkeypatch.setattr(fake_provider.Script, "next_step", hold)
    log = tmp_path / "calls"
    server = fake_provider.serve([{"text": "first reply"}, {"text": "second reply"}], log)
    try:
        config = ("model:\n  provider: custom\n  default: local-model\n  reasoning_effort: medium\n"
                  f"  api_key: test\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (tmp_path / "config.yaml").write_text(config)
        key = {"session": "busy-chat"}
        with closing(Client(tmp_path)) as client:
            client.ok("turn.send", {**key, "request": "first", "text": "one", "create": {"reasoning": "low"}})
            try:
                assert started.wait(20)
                assert client.ok("sessions.get", key)["reasoning"] == "low"
                assert client.ok("sessions.update", {**key, "reasoning": "high"})["reasoning"] == "high"
                assert client.ok("session.info", key)["reasoning"] == "low"
                client.ok("turn.send", {**key, "request": "second", "text": "two", "mode": "queue"})
            finally:
                release.set()
            messages = client.until("sessions.messages", lambda page: len(page["messages"]) >= 4, key)
            assert [row["role"] for row in messages["messages"]] == ["user", "assistant", "user", "assistant"]
        with closing(Client(tmp_path)) as client:
            assert client.ok("session.info", key)["reasoning"] == "high"
        calls = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        assert [body["reasoning_effort"] for body in calls if body.get("tools")] == ["low", "high"]
        assert (tmp_path / "config.yaml").read_text() == config
    finally:
        release.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("raw", [
    '{"_reasoning":{"model":"local-model","provider":"custom","level":"unknown"}}',
    '{"_reasoning":{"model":"other-model","provider":"custom","level":"high"}}',
    '{"_reasoning":{"model":"local-model","provider":"another","level":"high"}}',
    '{"_reasoning":["high"]}',
    'broken json',
])
def test_old_or_malformed_settings_do_not_escape_their_route(tmp_path: Path, raw: str) -> None:
    _seed(tmp_path)
    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.execute("UPDATE sessions SET model_config=? WHERE id='continued'", (raw,)))
    with closing(Client(tmp_path)) as client:
        assert client.ok("sessions.get", ROOT)["reasoning"] is None
        assert client.ok("session.info", ROOT)["reasoning"] == "medium"
        if raw == "broken json":
            assert client.fails("sessions.update", {**ROOT, "reasoning": "high"}) == "conflict"
    with closing(open_state(tmp_path)) as db:
        current, prompt = db.read(lambda conn: conn.execute(
            "SELECT s.model_config, COALESCE(s.system_prompt, p.prompt) FROM sessions s"
            " LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash WHERE s.id='continued'").fetchone())
    if raw == "broken json":
        assert current == raw   # a value this build cannot read is never rewritten
        return
    # The stored setting is kept as it was; opening the chat rebuilt its stale prompt (`main`'s runtime check) and
    # recorded that prompt's stable head beside it (harness 14d), exactly the keys stable_prompt() gives for it.
    stored = json.loads(current)
    assert stored == {**json.loads(raw), **stable_prompt(prompt, stored[STABLE_PROMPT_CHARS])}
    assert 0 < stored[STABLE_PROMPT_CHARS] < len(prompt)


def test_effort_checked_against_the_same_route_that_is_written(tmp_path: Path) -> None:
    from hermes.store.catalog import Catalog, EffortChange, EffortConflict

    _seed(tmp_path)
    with closing(open_state(tmp_path)) as db:
        sessions = Catalog(db)
        old = EffortChange("local-model", "custom", "high")
        moved = sessions.update(ROOT["session"], model="second-model")
        with pytest.raises(EffortConflict):
            sessions.update(TIP["session"], title="stale", effort=old)
        assert sessions.get(ROOT["session"]) == moved


def test_picker_vocabulary_matches_wire_constraints() -> None:
    from hermes.model import catalog, supported_efforts

    assert supported_efforts("openai-codex", "gpt-5.2") == ("none", "low", "medium", "high", "xhigh")
    assert "max" in supported_efforts("openai-codex", "gpt-5.6")
    assert "none" not in supported_efforts("anthropic", "claude-opus-5-5")
    assert not supported_efforts("anthropic", "claude-haiku-4-5")
    assert "xhigh" not in supported_efforts("anthropic", "claude-sonnet-4-6")
    assert "high" in supported_efforts("deepseek", "deepseek-v4")
    assert not supported_efforts("deepseek", "deepseek-v3")
    # gemini left core with main's google plugin (no per-model levels declared for the API key provider, so main's
    # `hermes model` offered its whole ladder): core's table does not know it; the port maps the level as main's did.
    assert "gemini" not in catalog().providers
    assert supported_efforts("gemini", "gemini-4-neon") == supported_efforts("not-a-provider", "m")
