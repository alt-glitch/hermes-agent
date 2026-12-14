"""The file operation records its own change, even after a compacted result or a repeated id."""

import json
from pathlib import Path

import pytest
from tests.integration.test_tools_remote_files import _context

from hermes.agent.compaction.row_kinds import Entry
from hermes.agent.conversation import rows
from hermes.agent.conversation.parts import Stub, StubKind
from hermes.agent.setup import record
from hermes.agent.transcript import RowMeta, Transcript
from hermes.core.config.store import Config
from hermes.core.edits import FileEdit
from hermes.core.home import Home
from hermes.model import AssistantTurn, Finish, ToolCall
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface, run_tool


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("guest", [False, True])
def test_only_verified_changes_survive_restore_and_compaction(tmp_path: Path, guest: bool) -> None:
    ctx = _context(tmp_path) if guest else ToolContext(
        Home.at(tmp_path / "home"), tmp_path, {}, Config({}), "s", "desktop", ConversationState())
    root = tmp_path / "sandbox" if guest else tmp_path
    path = str(root / "note.md")
    surface = build_surface(SurfaceContext("cli", "gpt-5", "openai", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("file",), assume_available=True))
    history = []
    transcript = Transcript("system", sink=lambda row, meta: history.append(record(row, meta)))

    def check(tool: str, args: dict[str, str], expected: tuple[FileEdit, ...]) -> None:
        call = ToolCall("reused", tool, json.dumps(args))
        transcript.append_assistant(AssistantTurn("", (call,), Finish.TOOL_CALLS))
        transcript.start(call.id)
        outcome = run_tool(call, surface, ctx).outcome
        assert outcome.edits == expected, outcome.content
        assert transcript.add_result(call.id, outcome)
        assert not transcript.add_result(call.id, outcome)
        row = history[-1]
        assert "edits" not in row.content and row.content == outcome.content
        restored = rows.result(row)
        assert restored.edits == expected
        shortened = Entry({"role": "tool", "content": row.content},
                          restored).shortened(Stub(StubKind.STUB, "short"))
        stored = record(shortened.row, RowMeta(message=shortened.message))
        assert rows.result(stored).edits == expected

    args = {"path": "note.md", "content": "one\ntwo\n"}
    check("write_file", args, (FileEdit(path, 2, 0, not guest),))
    check("write_file", args, ())
    check("patch", {"path": "note.md", "old_string": "two", "new_string": "three"},
          (FileEdit(path, 1, 1, not guest),))
    check("patch", {"path": "note.md", "old_string": "absent", "new_string": "void"}, ())
    patch = "*** Add File: plan.md\n+four\n+five\n*** Delete File: note.md"
    check("patch", {"patch": patch}, (FileEdit(str(root / "plan.md"), 2, 0, not guest),
                                       FileEdit(path, 0, 2, not guest)))
