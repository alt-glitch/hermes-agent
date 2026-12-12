"""The Portal meter reads a stored conversation without starting a turn or resuming it."""

import json
from contextlib import closing
from pathlib import Path

from tests.integration.test_rpc_session_actions import ROOT, TIP, _chat
from tests.integration.test_rpc_settings import Client

from hermes.store import MessageRecord, SessionRecord, SessionStore, UsageDelta, open_state


def test_idle_context_separates_measured_occupancy_from_frozen_categories(tmp_path: Path) -> None:
    tools = [{"function": {"name": "read_file"}}, {"function": {"name": "mcp_calendar"}}]
    pin = json.dumps({"tools": tools})
    (tmp_path / "config.yaml").write_text("model:\n  default: private-model\n  context_length: 8000\n")
    with closing(open_state(tmp_path)) as db:
        store = SessionStore(db)
        store.track_usage("meter", ())
        store.create(SessionRecord("meter", "desktop", "private-model", 1, None, "default", None,
                                   "abcd\n\n<available_skills>secret</available_skills>", pin, "custom", ""),
                     MessageRecord("user", "private text", 1))
        store.append("meter", MessageRecord("assistant", "reply", 2), UsageDelta(1, 1990, 10))
        store.end("meter", "done", 3)
    with closing(Client(tmp_path)) as client:
        params = {"session": "meter"}
        report = client.ok("session.context_breakdown", params)
        assert report["context_used"] == 2000 and report["context_max"] == 8000
        assert report["source"] == "provider_usage"
        costs = {row["id"]: row["tokens"] for row in report["categories"]}
        assert set(costs) == {"system_prompt", "skills", "tool_definitions", "mcp", "conversation"}
        assert costs["system_prompt"] == 1
        assert costs["mcp"] == (len(json.dumps(tools[1:])) + 3) // 4
        assert sum(costs.values()) == report["estimated_total"] < 2000
        assert all(text not in json.dumps(report) for text in ("private text", "secret", "mcp_calendar"))
        with closing(open_state(tmp_path)) as db:
            assert db.read(lambda c: c.execute("SELECT ended_at FROM sessions").fetchone()[0]) == 3
            SessionStore(db).append("meter", MessageRecord("user", "later", 4))
        updated = client.ok("session.context_breakdown", params)
        assert updated["context_used"] > 2000 and updated["source"] == "provider_usage_plus_estimate"
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: c.execute("UPDATE messages SET content='edited' WHERE content='private text'"))
        changed = client.ok("session.context_breakdown", params)
        assert changed["source"] == "local_estimate" and changed["context_used"] == changed["estimated_total"]
    assert not (tmp_path / "skills").exists()


def test_idle_context_follows_compression_without_guessing_an_unknown_window(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
        db.write(lambda c: c.execute("INSERT INTO system_prompts(hash, prompt) VALUES ('pin','broken JSON')"))
        db.write(lambda c: c.execute("UPDATE sessions SET model='private-model', billing_provider='custom',"
                                     " system_prompt='short', tool_names='pin' WHERE id='continued'"))
    with closing(Client(tmp_path)) as client:
        report = client.ok("session.context_breakdown", ROOT)
        assert client.ok("session.context_breakdown", TIP) == report
        costs = {row["id"]: row["tokens"] for row in report["categories"]}
        assert set(costs) == {"system_prompt", "conversation"} and costs["system_prompt"] == 2
        assert report["context_max"] == 0 and report["context_used"] > 0
        assert client.call("session.context_breakdown", {"session": "missing"})["error"]
