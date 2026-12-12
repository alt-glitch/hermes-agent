"""Deleting settled gateway work preserves only the original retry receipts."""

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import requires_main
from test_cli_sessions_vs_main import case_env, run

from hermes.store.sessions import open_state


def seed(home: Path) -> None:
    open_state(home).close()
    with closing(sqlite3.connect(home / "state.db")) as conn, conn:
        conn.execute("INSERT INTO sessions (id, source, started_at, ended_at, message_count)"
                     " VALUES ('done', 'cli', 1, 2, 1), ('done-more', 'cli', 1, NULL, 1)")
        conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('done','user','secret',1)")
        conn.execute("""INSERT INTO session_admissions (admission_id, request_id, principal_id, target_session_id,
                     lineage_json, payload_json, payload_digest, intent, status, outcome)
                     VALUES ('job', 'req', 'person', 'done', '["done"]', '{"text":"secret"}', 'abc',
                             'queue', 'terminal', 'ok')""")
        conn.execute("INSERT INTO worker_executions VALUES ('work','done','child',1,2,'terminal','digest',2)")
        body = b'{"payload":{"operation":"execution.finish","payload":{}},"target":"done"}'
        finish = hashlib.sha256(body).hexdigest()
        conn.execute("""INSERT INTO worker_receipts VALUES ('work',1,'read','{"history":"secret"}'),
                        ('work',2,?,'{"closed":true}')""", (finish,))
        conn.execute("""INSERT INTO gateway_routing VALUES ('','gone','{"session_id":"done"}',2),
                        ('','other','{"session_id":"done-more"}',2)""")
        conn.executemany("INSERT INTO state_meta VALUES (?,?)", [
            ("gateway.admission.result.v1.job", json.dumps({
                "result": {"messages": [{"role": "assistant", "content": None}], "final_response": "received",
                           "_turn_user_row": "secret", "last_reasoning": "secret", "tools": ["secret"]},
                "_stored": {"v": 1, "reply_ref": 0}})),
            ("gateway.local_policy.v1:origin", '{"entry":{"session_id":"done"},"request":"secret"}'),
            ("gateway.local_policy.v1:done", '{"entry":{"session_id":"done-more"}}'),
            ("gateway.api.settings.v1.done", "secret"), ("gateway.viewer_close.v1:done", "secret"),
            ("gateway.api.binding.v1.done", "secret"), ("gateway.api.conversation.v1.mine", "done"),
            ("gateway.mutation.v1.m1", '{"result":{"target_message":{"session_id":"done","text":"secret"}}}'),
            ("gateway.mutation.v1.m2", '{"result":{"session_id":"done-more","title":"done"}}'),
        ])


def receipts(home: Path, before: float) -> tuple:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        rows = [conn.execute(f"SELECT * FROM {table}").fetchall() for table in
                ("session_admissions", "worker_executions", "worker_receipts", "gateway_routing")]
        assert rows[:3] == [[], [], []]
        assert [r[1] for r in rows[3]] == ["other"]
        state = {key: json.loads(value) for key, value in conn.execute(
            "SELECT key,value FROM state_meta WHERE key GLOB 'gateway.*'")}
    for key in ("gateway.terminal_admission.v1.job", "gateway.terminal_worker.v1.work",
                "gateway.retired_session.v1.done"):
        assert before <= state[key].pop("retired_at") <= time.time()
    assert "secret" not in json.dumps(state)
    assert state["gateway.admission.result.v1.job"]["result"] == {"messages": [], "final_response": "received"}
    assert state["gateway.terminal_worker.v1.work"]["receipts"][1]["result_json"] == '{"closed":true}'
    assert state["gateway.mutation.v1.m2"]["result"]["title"] == "done"
    return rows, state


@requires_main
@pytest.mark.parametrize("action", ["delete done --yes", "prune --older-than 90 --yes"])
def test_terminal_receipts_match_the_original(tmp_path: Path, action: str) -> None:
    results = []
    for new in (False, True):
        case = tmp_path / ("new" if new else "old")
        home = case / "h"
        seed(home)
        before = time.time()
        result = run(["sessions", *action.split()], case_env(case), new)
        assert result[2] == 0, result
        results.append((result, receipts(home, before)))
    assert results[0] == results[1]
