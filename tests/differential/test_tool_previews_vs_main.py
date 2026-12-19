"""A transcript page that asks for tool output previews cuts the same rows to the same text as `main` (HADESK-352).

`main` writes the conversation and reads it back with `TranscriptRead(tool_preview_chars=N)` (its SQL projection);
the rewrite reads the same `state.db` through `sessions.messages{tool_preview_chars}`. Each tool row must agree on
the text sent and on the whole length (`content_truncated` / `content_bytes` / `content_chars` against
`ToolResultPart.cut`). The rows are the cases `main`'s fix history is about: a row without a tool name stays whole
(cc4a603d89); only the delivery call's own result stays whole, not a call beside it (e804151c38); a plugin result
whose turn's reply names media stays whole however many other chats' rows lie between (d4a4fa996a); the three JSON
envelope families keep their status fields with a spaces-only left trim (42c5b3d389).
"""

from contextlib import closing
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.rpc import methods as m
from hermes.rpc.handlers.records import transcript_message
from hermes.rpc.handlers.sessions import message_page
from hermes.rpc.types import SessionId, ToolOutputCut, ToolResultPart
from hermes.store import open_state
from hermes.store.catalog import Catalog

LIMIT = 40
SESSION = "previewed"

MAIN = r"""
import json, os, sys
from pathlib import Path
from persistence_assembly import open_persistence, profile_scope
from persistence.conversation.messages import NewMessage, TranscriptRead
from persistence.conversation.sessions import NewSession

rows = json.load(sys.stdin)
with open_persistence(profile_scope(home=Path(os.environ["HERMES_HOME"]))) as store:
    for sid in ("previewed", "elsewhere"):
        store.sessions.create(NewSession(session_id=sid, source="desktop"))
    for n, (sid, row) in enumerate(rows):
        store.messages.append(sid, NewMessage(
            row["role"], row["content"], 1780000000 + n, tool_calls=tuple(row.get("tool_calls", ())),
            tool_name=row.get("tool_name"), tool_call_id=row.get("tool_call_id")))
    out = []
    for limit in (None, 40):
        read = store.messages.read_transcript("previewed", TranscriptRead(tool_preview_chars=limit))
        out.append([{"uid": r.message_uid, "role": r.role, "content": r.content, "cut": r.content_truncated,
                     "bytes": r.content_bytes, "chars": r.content_chars} for r in read])
    print(json.dumps(out))
"""


def _call(ident: str, name: str, arguments: str) -> dict[str, object]:
    return {"id": ident, "type": "function", "function": {"name": name, "arguments": arguments}}


def _tool(name: str | None, call: str, content: str, session: str = SESSION) -> tuple[str, dict[str, object]]:
    return session, {"role": "tool", "content": content, "tool_name": name, "tool_call_id": call}


def _rows() -> list[tuple[str, dict[str, object]]]:
    long = "line of output\n" * 20
    delivery = '{"command": "hermes -p bob chat -q \\"Message from alice: hello\\""}'
    elsewhere = [("elsewhere", {"role": "user" if n % 2 == 0 else "assistant", "content": f"other chat {n}"})
                 for n in range(70)]
    calls = [_call(f"c{n}", name, "{}") for n, name in enumerate(
        ["terminal", "terminal", "patch", "web_extract", "execute_code", "read_file", "read_file", "search_files",
         "terminal", "terminal", "terminal", "read_file"])]
    return [
        (SESSION, {"role": "user", "content": "go"}),
        (SESSION, {"role": "assistant", "content": "", "tool_calls": calls}),
        _tool("terminal", "c0", '{"output": "' + "x" * 200 + '", "exit_code": 0, "error": null, "cwd": "/w"}'),
        _tool("terminal", "c1", long),
        _tool(None, "c1", long),
        _tool("patch", "c2", long),
        _tool("web_extract", "c3", "é" * 100),
        _tool("execute_code", "c4", '{"stdout": "' + "a" * 90 + '", "stderr": "' + "b" * 90 + '", "success": true}'),
        _tool("read_file", "c5", '\n{"content": "' + "r" * 90 + '", "total_lines": 3}'),
        _tool("read_file", "c6", '  {"content": "' + "r" * 90 + '", "total_lines": 3, "path": "/a"}'),
        _tool("search_files", "c7", '{"matches_text": "' + "m" * 90 + '", "count": 2, "truncated": false}'),
        _tool("terminal", "c8", '{"exit_code": 1, "note": "' + "n" * 90 + '"}'),
        _tool("terminal", "c9", "MEDIA:/tmp/picture.png " + long),
        _tool("terminal", "c10", "short"),
        _tool("terminal", "c11", '{"output": "o", "error": "' + "e" * 90 + '", "exit_code": 2}'),
        (SESSION, {"role": "assistant", "content": "Here you go."}),
        # a plugin result whose turn's reply names media: whole, with another chat's rows in between
        (SESSION, {"role": "user", "content": "draw"}),
        (SESSION, {"role": "assistant", "content": "", "tool_calls": [_call("p1", "my_plugin", "{}")]}),
        _tool("my_plugin", "p1", long),
        *elsewhere[:20],
        (SESSION, {"role": "assistant", "content": "MEDIA:/tmp/drawn.png"}),
        # a plugin result whose media reply only comes in a later turn: cut
        (SESSION, {"role": "user", "content": "again"}),
        (SESSION, {"role": "assistant", "content": "", "tool_calls": [_call("p2", "my_plugin", "{}")]}),
        _tool("my_plugin", "p2", long),
        (SESSION, {"role": "assistant", "content": "Done."}),
        (SESSION, {"role": "user", "content": "now the picture"}),
        (SESSION, {"role": "assistant", "content": "MEDIA:/tmp/late.png"}),
        # the delivery call's own result stays whole; the terminal call beside it is cut
        (SESSION, {"role": "user", "content": "tell bob"}),
        (SESSION, {"role": "assistant", "content": "",
                   "tool_calls": [_call("d1", "terminal", delivery), _call("d2", "terminal", '{"command": "ls"}')]}),
        *elsewhere[20:],
        _tool("terminal", "d1", long),
        _tool("terminal", "d2", long),
        (SESSION, {"role": "assistant", "content": "Told him."}),
    ]


def _ours(home: Path, limit: int | None) -> list[dict[str, object]]:
    with closing(open_state(home)) as db:
        page = message_page(Catalog(db), m.ReadMessages(session=SessionId(SESSION), limit=500), limit)
    out: list[dict[str, object]] = []
    for message in page.messages:
        cut = next((part for part in message.parts if isinstance(part, ToolOutputCut)), None)
        out.extend({"uid": message.id, "content": part.content, "cut": cut is not None,
                    "bytes": cut.bytes if cut else None, "chars": cut.chars if cut else None}
                   for part in message.parts if isinstance(part, ToolResultPart))
    return out


def _theirs(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    return [{key: row[key] for key in ("uid", "content", "cut", "bytes", "chars")} for row in rows
            if row["role"] == "tool"]


@requires_baseline
def test_a_previewed_page_cuts_the_rows_mains_cuts_to_the_same_text(tmp_path: Path) -> None:
    whole, previewed = run_baseline(MAIN, _rows(), home=str(tmp_path))
    theirs = _theirs(previewed)
    assert sum(bool(row["cut"]) for row in theirs) == 11, "the fixture exercises both kept and cut rows"
    assert _ours(tmp_path, LIMIT) == theirs
    # without the parameter every output goes whole, as main's page without it (f41f44189a)
    assert _ours(tmp_path, None) == _theirs(whole)


@requires_baseline
def test_a_previewed_row_reads_whole_on_its_own(tmp_path: Path) -> None:
    whole, _previewed = run_baseline(MAIN, _rows(), home=str(tmp_path))
    wanted = {row["uid"]: row["content"] for row in _theirs(whole)}
    cut = [row for row in _ours(tmp_path, LIMIT) if row["cut"]]
    assert cut
    with closing(open_state(tmp_path)) as db:
        catalog = Catalog(db)
        for row in cut:
            stored = catalog.shown_message(SessionId(SESSION), str(row["uid"]))
            assert stored is not None
            parts = transcript_message(stored).parts
            assert not any(isinstance(part, ToolOutputCut) for part in parts)
            assert isinstance(parts[0], ToolResultPart) and parts[0].content == wanted[row["uid"]]
        assert catalog.shown_message(SessionId("elsewhere"), str(cut[0]["uid"])) is None
