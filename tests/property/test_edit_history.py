"""A stored edit's presentation stays with the exact tool result that landed it."""

import json
from dataclasses import replace

from hermes.agent.conversation import codec
from hermes.agent.conversation.parts import Ending
from hermes.core.edits import FileEdit
from hermes.rpc.handlers.records import message_of
from hermes.rpc.types import ToolResultPart
from hermes.store.catalog import StoredMessage
from hermes.tools import Status


def test_legacy_preview_rides_the_result_without_becoming_model_text() -> None:
    diff = "Review\n\x1b[31m-old\x1b[0m\n\x1b[32m+new\x1b[0m\n\x1b]8;;file:///work/test.py\x07+more\x1b]8;;\x07"
    text = json.dumps({"bytes_written": 9, "files_modified": ["/work/test.py"]})
    row = StoredMessage(1, "id", "chat", "tool", text, (), (), "call", "write_file", None, None, 1,
                        display_metadata={"tool_result_metadata": {"inline_diff": diff}})
    part, = message_of(row).parts
    assert isinstance(part, ToolResultPart)
    assert part.content == text
    assert part.edits == (FileEdit("/work/test.py", 2, 1, True),)
    for rejected in (replace(row, tool_name="read_file"), replace(row, display_metadata=None),
                     replace(row, content='{"resolved_path":"x","error":"disk full"}')):
        result, = message_of(rejected).parts
        assert isinstance(result, ToolResultPart) and result.edits == ()


def test_patches_need_landed_edits_and_exclude_unified_diff_headers() -> None:
    text = json.dumps({"diff": "--- a/a\n+++ b/a\n@@\n-one\n+other\n", "path": "a"})
    for status in Status:
        row = StoredMessage(1, "id", "chat", "tool", text, (), (), "call", "patch", None, None, 1,
                            display_metadata=codec.tool_parts(Ending(status), None, text))
        result, = message_of(row).parts
        assert isinstance(result, ToolResultPart)
        assert result.edits == ((FileEdit("a", 1, 1, False),) if status is Status.OK else ())


def test_changed_or_malformed_metadata_cannot_claim_another_edits_counts() -> None:
    counts = (FileEdit("a", 3, 2, False),)
    metadata = codec.tool_parts(Ending(Status.OK), None, "{}", counts)
    assert metadata
    assert codec.file_edits("write_file", "{}", metadata, Status.OK) == counts
    assert codec.file_edits("write_file", "changed", metadata, Status.OK) == ()
    damaged = json.loads(json.dumps(metadata))
    for invalid in (True, -1, 2**63, None, "3"):
        damaged[codec.KEY]["parts"][0]["edits"][0]["added"] = invalid
        assert codec.file_edits("write_file", "{}", damaged, Status.OK) == ()


def test_legacy_guest_patch_cannot_select_an_identical_host_path() -> None:
    diff = "-local-looking\n+from guest"
    text = json.dumps({"diff": diff, "resolved_path": "/work/test.py"})
    row = StoredMessage(1, "id", "chat", "tool", text, (), (), "call", "patch", None, None, 1,
                        display_metadata={"tool_result_metadata": {"inline_diff": diff}})
    result, = message_of(row).parts
    assert isinstance(result, ToolResultPart)
    assert result.edits == (FileEdit("/work/test.py", 1, 1, False),)
