"""Terminal calls with an approval field in their own result, one per original call.

Read two projections in one SQLite snapshot. A compaction can carry an old call into a new
session. A provider can also reuse the same id for different commands. Keep at most one copy
of a call and reject ambiguous ids even if the other use is older than the requested window.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from hermes.core import ids
from hermes.core.json import NotJson, parse_json
from hermes.core.units import EpochSeconds


class TerminalReceipt(NamedTuple):
    command: str
    notes: frozenset[str]


def _key(value: object) -> ids.ToolCallId:
    """Legacy Responses calls have call_id|item_id, but their results may have just call_id."""
    return ids.tool_call_id(value.partition("|")[0].strip() if isinstance(value, str) else value)


def _calls(raw: object) -> Iterator[tuple[ids.ToolCallId, str]]:
    if not isinstance(raw, str):
        return
    try:
        calls = parse_json(raw)
    except NotJson:
        return
    if not isinstance(calls, list):
        return
    for call in calls:
        if not isinstance(call, dict) or not isinstance(fn := call.get("function"), dict):
            continue
        if fn.get("name") != "terminal":
            continue
        try:
            key = _key(call.get("id"))
            args = fn.get("arguments")
            if isinstance(args, str):
                args = parse_json(args)
        except (ids.InvalidId, NotJson):
            continue
        if isinstance(args, dict) and isinstance(command := args.get("command"), str) and command.strip():
            yield key, command


type Notes = dict[ids.ToolCallId, dict[ids.SessionId, set[str]]]


def _results(conn: sqlite3.Connection, since: EpochSeconds) -> Notes:
    results: Notes = {}
    decoder = json.JSONDecoder()
    for session, key, content in conn.execute(
        "SELECT session_id, tool_call_id, content FROM messages "
        "WHERE role='tool' AND tool_name='terminal' AND timestamp>=? AND content LIKE '%approval%'",
        (since,),
    ):
        if not isinstance(content, str):
            continue
        try:
            # A plugin may append notices to the terminal's JSON. Only the leading object is evidence.
            value, _ = decoder.raw_decode(content)
            sid = ids.stored_session_id(session)
            ref = _key(key)
        except (ValueError, RecursionError):
            continue
        if isinstance(value, dict) and isinstance(note := value.get("approval"), str):
            results.setdefault(ref, {}).setdefault(sid, set()).add(note)
    return results


def read(path: Path, since: EpochSeconds) -> tuple[TerminalReceipt, ...]:
    """Open even an alternate database strictly read-only, without upgrading its schema."""
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        results = _results(conn, since)
        if not results:
            return ()
        seen: dict[ids.ToolCallId, str] = {}
        receipts: dict[ids.ToolCallId, set[str]] = {}
        for session, recent, raw in conn.execute(
            "SELECT session_id, timestamp>=?, tool_calls FROM messages "
            "WHERE role='assistant' AND tool_calls IS NOT NULL ORDER BY id", (since,),
        ):
            for key, command in _calls(raw):
                if key not in results:
                    continue
                if seen.setdefault(key, command) != command:
                    del results[key]
                    receipts.pop(key, None)
                elif recent and (notes := results[key].get(session)):
                    receipts.setdefault(key, set()).update(notes)
        return tuple(TerminalReceipt(seen[key], frozenset(notes)) for key, notes in receipts.items())
