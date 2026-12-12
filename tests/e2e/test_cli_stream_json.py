"""A real single-query process, including a tool call, with JSON lines as its only stdout."""

import json

from tests.e2e.test_cli_chat_query import SID, TOOL_TURN, World
from tests.e2e.test_cli_chat_query import world as world


def test_pipe_only_sees_records(world: World) -> None:
    done = world.run(TOOL_TURN, "chat", "-q", "Run echo.", "--format", "stream-json")
    assert done.returncode == 0, done.stderr
    records = [json.loads(line) for line in done.stdout.splitlines()]
    init, call, result, *deltas, final = records
    assert (init["type"], init["subtype"]) == ("system", "init")
    assert call["type"] == "tool_use" and call["name"] == "terminal"
    assert call["input"]["command"] == "echo hello-from-tool"
    assert result["type"] == "tool_result" and result["tool_call_id"] == call["tool_call_id"]
    assert not result["is_error"] and "hello-from-tool" in result["output"]
    assert len(deltas) > 1 and all(event["type"] == "text" for event in deltas)
    assert "".join(event["text"] for event in deltas) == final["text"] == "The tool printed hello-from-tool."
    assert final["type"] == "result" and final["exit_code"] == 0 and final["tokens"]["output"] == 10
    assert SID.fullmatch(final["session_id"]) and f"session_id: {final['session_id']}" in done.stderr


def test_bom_and_invalid_utf8_in_query_file(world: World) -> None:
    prompt = world.work / "prompt"
    prompt.write_bytes(b"\xef\xbb\xbfhello \xff")
    done = world.run([{"reasoning": "hidden", "text": "OK"}],
                     "chat", "--query-file", str(prompt), "--format", "stream-json")
    assert done.returncode == 0, done.stderr
    assert "hidden" not in done.stdout
    assert json.loads(done.stdout.splitlines()[-1])["text"] == "OK"
    assert world.requests()[0]["messages"][-1]["content"] == "hello \ufffd"
