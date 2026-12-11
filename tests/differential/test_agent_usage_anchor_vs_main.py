"""A long chat's first resumed request should respect the original provider's token count."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from baseline import requires_baseline, run_baseline
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session

CAPTURE = """
import json, sys
from agent.usage_anchor import capture_usage_anchor
print(json.dumps(capture_usage_anchor(60000, 100, json.load(sys.stdin))))
"""


@requires_baseline
@pytest.mark.parametrize("change", ["none", "earlier message", "last message", "invalid metadata"])
def test_resume_trusts_only_an_unchanged_priced_prefix(tmp_path: Path, change: str) -> None:
    steps = [{"text": f"answer {n}"} for n in range(8)]
    config = "  context_length: 64000\ncompression:\n  threshold_tokens: 8000\n"
    with provider(tmp_path, steps, config, aux_text="## Active Task\nGo on.") as (home, env, log):
        with Session.open(home, environ=env, cwd=tmp_path / "work", session_id="anchored") as session:
            for index in range(6):
                session.run_turn(f"turn {index}: " + "alpha " * 400)
        with closing(sqlite3.connect(home.path / "state.db")) as db, db:
            db.row_factory = sqlite3.Row
            history = db.execute("SELECT role, content, api_content, tool_call_id FROM messages "
                                 "WHERE session_id = 'anchored' ORDER BY id").fetchall()
            anchor = run_baseline(CAPTURE, [dict(row) for row in history[:-1]])
            assert anchor["base_count"] == 11
            metadata = json.dumps({"_usage_anchor": anchor}) if change != "invalid metadata" else "{"
            db.execute("UPDATE sessions SET model_config = ? WHERE id = 'anchored'", (metadata,))
            db.execute("UPDATE messages SET token_count = NULL WHERE session_id = 'anchored'")
            if change in ("earlier message", "last message"):
                index = 0 if change == "earlier message" else 5
                db.execute("UPDATE messages SET content = 'edited' WHERE content LIKE ?", (f"turn {index}:%",))
        before = len(bodies(log))
        with Session.resume(home, "anchored", environ=env) as resumed:
            resumed.run_turn("and now?")
        requests = bodies(log)[before:]
    assert requests and "tools" in requests[-1]
    assert ("tools" not in requests[0]) == (change == "none")
