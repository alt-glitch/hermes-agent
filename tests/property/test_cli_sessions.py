"""`hermes sessions list` properties.

C08 (several divergent definitions of "compression continuation edge"): for any session forest,
the listing shows each visible conversation exactly once, under an id that belongs to that
conversation and that nothing continues (its live tip), and shows nothing else: a listing never
misses a conversation, never shows one twice, never shows a subagent run, a hidden or archived row,
or a segment of another conversation. "Conversation" is the reference relation below, written
once in Python: a child continues its parent when the parent ended for compression, no fork or
reset marker names that parent and the child is not a delegate run.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.store.sessions import SessionFilter, SessionReader, open_state, open_state_reader

KINDS = ["root", "compression", "branch", "reset", "delegate", "subagent", "fork-other"]


@dataclass(frozen=True)
class Row:
    kind: str
    parent: int  # index of an earlier row (ignored for "root")
    other: int  # the row a "fork-other" marker names
    hidden: bool
    archived: bool


rare = st.sampled_from([False, False, False, True])
rows_strategy = st.lists(st.builds(Row, st.sampled_from(KINDS), st.integers(0, 30), st.integers(0, 30), rare, rare),
                         max_size=14)


def _shape(rows: list[Row]) -> list[tuple[str, int | None, dict[str, str], str | None, bool, bool]]:
    """(id, parent index, marker, end_reason, hidden, archived) per row; parents always come first."""
    shaped = []
    ends: dict[int, str] = {}
    for i, row in enumerate(rows):
        kind = "root" if i == 0 else row.kind
        parent = None if kind == "root" else row.parent % i
        if kind in ("compression", "fork-other") and parent is not None:
            ends[parent] = "compression"
        shaped.append((kind, parent, row))
    out = []
    for i, (kind, parent, row) in enumerate(shaped):
        sid = f"s{i:02d}"
        pid = f"s{parent:02d}" if parent is not None else ""
        named = f"s{row.other % len(rows):02d}"
        marker = {"branch": {"_branched_from": pid}, "reset": {"_reset_from": pid}, "delegate": {"_delegate_from": pid},
                  "fork-other": {"_branched_from": named if named != pid else sid}}.get(kind, {})
        out.append((sid, parent, marker, ends.get(i), row.hidden, row.archived))
    return out


def _continues(child: tuple, parent: tuple) -> bool:
    _, _, marker, _, _, _ = child
    named = {marker.get(k) for k in ("_branched_from", "_reset_from", "_delegate_from")}
    return parent[3] == "compression" and parent[0] not in named and "_delegate_from" not in marker


def expected(shaped: list[tuple]) -> dict[str, set[str]]:
    """Visible conversation root -> the ids of its segments."""
    root_of: dict[str, str] = {}
    for sid, parent, *_ in shaped:
        if parent is not None and _continues(shaped[int(sid[1:])], shaped[parent]):
            root_of[sid] = root_of[shaped[parent][0]]
        else:
            root_of[sid] = sid
    conversations: dict[str, set[str]] = {}
    for sid, parent, marker, _end, hidden, archived in shaped:
        if root_of[sid] != sid or hidden or archived or "_delegate_from" in marker:
            continue
        if parent is not None and not ({"_branched_from", "_reset_from"} & set(marker)):
            continue  # a subagent run
        conversations[sid] = {s for s, r in root_of.items() if r == sid}
    return conversations


def _build(home: Path, shaped: list[tuple]) -> None:
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("BEGIN")
    for i, (sid, parent, marker, end, hidden, archived) in enumerate(shaped):
        conn.execute(
            "INSERT INTO sessions (id, source, parent_session_id, model_config, started_at, end_reason, hidden,"
            " archived, message_count) VALUES (?, 'cli', ?, ?, ?, ?, ?, ?, 1)",
            (sid, shaped[parent][0] if parent is not None else None, json.dumps(marker) if marker else None,
             1_700_000_000 + i, end, int(hidden), int(archived)))
    conn.execute("COMMIT")
    conn.close()


def _listed(shaped: list[tuple]) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        _build(home, shaped)
        db = open_state_reader(home)
        assert db is not None
        try:
            return [row.id for row in SessionReader(db).list_conversations(SessionFilter(), -1)]
        finally:
            db.close()


# A fork marker naming another row under a compression-ended parent: the presence rule lists the
# segment as its own conversation and also leaves its root un-projected, so one chat shows twice.
@example([Row("root", 0, 0, False, False), Row("fork-other", 0, 0, False, False)])
@example([Row("root", 0, 0, False, False), Row("compression", 0, 0, False, False),
          Row("compression", 1, 0, False, False), Row("branch", 1, 0, False, False)])
@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(rows_strategy)
def test_each_visible_conversation_listed_once_under_its_tip(rows: list[Row]) -> None:
    shaped = _shape(rows)
    want = expected(shaped)
    listed = _listed(shaped)
    assert len(listed) == len(set(listed)), f"a conversation is listed twice: {listed}"
    owner = {member: root for root, members in want.items() for member in members}
    assert sorted(owner[i] for i in listed if i in owner) == sorted(want), (listed, want)
    assert all(i in owner for i in listed), f"listed a row outside every visible conversation: {listed}"
    parents = {sid: shaped[p][0] for sid, p, *_ in shaped if p is not None}
    for i in listed:
        continued = [c for c, p in parents.items() if p == i and _continues(shaped[int(c[1:])], shaped[int(i[1:])])]
        assert not continued, f"{i} is listed but {continued} continues it"
