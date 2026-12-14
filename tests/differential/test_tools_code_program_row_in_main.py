"""A session this build wrote in code mode stays `main`'s to open (plans/codemode.md D10): the program's calls ride in
the execute_code row's `display_metadata`, so `main` resumes the session sending the model what it would have sent
without them (its outgoing copy drops `display_metadata`), and lists and exports its rows the same way."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.agent.conversation.parts import Ending, Output, ToolResult
from hermes.agent.setup import record
from hermes.agent.transcript import RowMeta
from hermes.core.ids import session_id, tool_call_id
from hermes.core.program import Program, ProgramCall, ProgramCallFailed, ProgramCallSucceeded, ProgramSucceeded
from hermes.core.units import epoch_seconds
from hermes.store import open_state
from hermes.tools import Status

MAIN_SIDE = """
import json, sys
from hermes_state import SessionDB
from agent.message_metadata import data_use_requirement, without_persistence_fields
db = SessionDB()
out = {}
for sid in json.load(sys.stdin):
    conversation = db.get_messages_as_conversation(sid)
    out[sid] = {"sent": [without_persistence_fields(m) for m in conversation],   # main's outgoing copy
                "data_use": sorted(data_use_requirement(conversation)),
                "rows": [{k: m.get(k) for k in ("role", "content", "tool_call_id", "tool_name")}
                         for m in db.get_messages(sid)],
                "export": [{k: m.get(k) for k in ("role", "content", "tool_call_id")}
                           for m in (db.export_session(sid) or {}).get("messages", [])]}
print(json.dumps(out))
"""

RESULT = '{"status": "success", "output": "lines: [1, 2]\\n", "tool_calls_made": 3}'
PROGRAM = Program(call=tool_call_id("call_1"), session=session_id("with-program"), started_at=epoch_seconds(1.78e9),
                  calls=(ProgramCall(index=0, tool="read_file", arguments='{"path": "a.txt"}',
                                     state=ProgramCallSucceeded(duration_s=0.01)),
                         ProgramCall(index=1, tool="read_file", arguments='{"path": "b.txt"}',
                                     state=ProgramCallSucceeded(duration_s=0.01)),
                         ProgramCall(index=2, tool="read_file", arguments='{"path": "missing.txt"}',
                                     state=ProgramCallFailed(status="error", message="not found", duration_s=0.0))),
                  state=ProgramSucceeded(duration_s=0.4))


def _session(conn: sqlite3.Connection, sid: str, program: Program | None) -> None:
    now = time.time()
    conn.execute("INSERT INTO sessions (id, source, started_at) VALUES (?, 'cli', ?)", (sid, now))
    call = {"id": "call_1", "type": "function",
            "function": {"name": "execute_code", "arguments": json.dumps({"code": "print(1)"})}}
    result = ToolResult("call_1", "execute_code", Output(RESULT), Ending(Status.OK, None, 0.5), (), program)
    tool = record({"role": "tool", "content": RESULT, "tool_call_id": "call_1"}, RowMeta(message=result))
    if program is not None:
        assert tool.display_metadata and "program" in json.dumps(tool.display_metadata)
    rows = [("user", "Count lines.", None, None, None, None),
            ("assistant", "", json.dumps([call]), None, None, None),
            ("tool", RESULT, None, "call_1", "execute_code",
             json.dumps(tool.display_metadata) if tool.display_metadata else None),
            ("assistant", "Two files.", None, None, None, None)]
    conn.executemany("INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id, tool_name,"
                     " display_metadata, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     [(sid, *row, now + i) for i, row in enumerate(rows)])


@requires_baseline
def test_main_resumes_a_code_mode_session_as_if_the_program_were_not_stored(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)):
        pass
    with closing(sqlite3.connect(tmp_path / "state.db")) as conn:
        _session(conn, "with-program", PROGRAM)
        _session(conn, "without", None)
        conn.commit()
    seen = run_baseline(MAIN_SIDE, ["with-program", "without"], home=str(tmp_path))
    with_program, without = seen["with-program"], seen["without"]
    tool = next(m for m in with_program["sent"] if m.get("role") == "tool")
    assert (tool["content"], tool["tool_call_id"]) == (RESULT, "call_1") and "display_metadata" not in tool
    assert with_program == without
