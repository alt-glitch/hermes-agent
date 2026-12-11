"""Conversation lineage computed by queries (`hermes.store.lineage`) equals the lineage overlay's.

Bug class: a listing changes when the lineage overlay is removed. Builds of the store before the
removal kept each session's conversation root and each root's activity in two `sessions` columns,
maintained by triggers on every write and derived by a backfill when a file arrived without them.
The queries that replace them must give, on any history, the same answer:

- the same root for every session (`root_of`, the whole-table walk `WALK`);
- the same members per root, oldest first (`members`, `members_walk`), none for a non-root;
- the same activity per root (`activity`, `ACTIVITY`).

Histories: sessions inserted in any order (a parent may arrive after its child), compression
continuations, /branch forks (`_branched_from`), /new resets (`_reset_from`), delegations
(`_delegate_from`, `created_source = 'subagent'`), adopted chats (`_chat_adopted`), tool sessions,
markers inherited from another row, parents re-pointed, ended or deleted later, messages with
timestamps inside and outside the trusted window, moved or deleted. When the parents ever formed a
ring (a damaged file), the triggers' answer depends on write order, so the judge there is the
overlay's backfill (what an upgrade derived for such a file): a session no walk from a root
reaches is its own root.

The overlay is kept as test data (`data/lineage_overlay.sql`, frozen from rw/core 59798bfea8).
A broken variant (the rule ignoring `_reset_from`) fails this property: evidence in
`_refs/tmp/core4/broken/lineage-*.txt`.
"""
from __future__ import annotations

import json
import sqlite3
from functools import cache
from pathlib import Path

from hypothesis import HealthCheck, event, example, given, settings
from hypothesis import strategies as st

from hermes.store import lineage
from hermes.store.db import statements

REPO = Path(__file__).resolve().parents[2]
OVERLAY = Path(__file__).with_name("data") / "lineage_overlay.sql"
IDS = [f"s{i}" for i in range(7)]
SOURCES = ["cli", "telegram", "subagent", "tool", "cron", "local"]
END_REASONS = [None, "compression", "compression", "compression", "session_reset", "branched", "user_exit"]
MARKERS = ["_branched_from", "_delegate_from", "_reset_from", "_chat_adopted"]
TIMES = [None, 100.0, 150.5, 220.0, 300.0, -5.0, 0.0, 4200000000.0, 9e12]

type Op = tuple[object, ...]


def _sections() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    current = ""
    for chunk in OVERLAY.read_text(encoding="utf-8").split("-- section: ")[1:]:
        current, _, body = chunk.partition("\n")
        found[current.strip()] = list(statements(body))
    return found


@cache
def overlay_file() -> bytes:
    """`main`'s schema 35 (the golden file) carrying the overlay, as the earlier store left it."""
    golden = (REPO / "contracts" / "db" / "state.db.sql").read_text(encoding="utf-8")
    order = ("CREATE TABLE", "CREATE VIRTUAL TABLE", "CREATE VIEW", "CREATE INDEX", "CREATE UNIQUE INDEX",
             "CREATE TRIGGER")
    found = [s for s in statements(golden) if "(auto)" not in s and not s.startswith("CREATE TABLE '")]
    conn = sqlite3.connect(":memory:", isolation_level=None)
    for statement in sorted(found, key=lambda s: next(i for i, o in enumerate(order) if s.startswith(o + " "))):
        conn.execute(statement)
    overlay = _sections()
    for statement in overlay["columns"] + overlay["objects"]:
        conn.execute(statement)
    # The full-text indexes play no part in lineage, and the random writes here (a message before
    # its session, a session changing scope) would trip the external-content index's own checks.
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE '%fts%'"
                                ).fetchall():
        conn.execute(f"DROP TRIGGER {name}")
    data = conn.serialize()
    conn.close()
    return data


def backfill(conn: sqlite3.Connection) -> None:
    """The overlay's derivation from the rows alone, as an upgrade ran it."""
    conn.execute("UPDATE sessions SET lineage_root_id = NULL, lineage_activity_at = NULL")
    for statement in _sections()["backfill"]:
        conn.execute(statement)


def config(draw: st.DrawFn, parent: str | None) -> str | None:
    markers = draw(st.lists(st.sampled_from(MARKERS), unique=True, max_size=2)) if draw(st.integers(0, 2)) == 0 else []
    values: dict[str, object] = {}
    for marker in markers:  # the parent (a fork), another row (inherited), a bare flag
        values[marker] = draw(st.sampled_from([parent or "s0", parent or "s0", "s5", True]))
    if values:
        return json.dumps(values)
    return draw(st.sampled_from([None, None, None, "{}", "not json"]))


def session(draw: st.DrawFn, at: int) -> Op:
    ident = IDS[at]
    # Mostly the previous id, so chains form; any id (a ring, a parent that comes later) or none.
    parent = draw(st.sampled_from([IDS[at - 1]] * 3 + [None, draw(st.sampled_from(IDS))])) if at else None
    return ("session", ident, parent, draw(st.sampled_from(["cli"] * 4 + SOURCES)),
            draw(st.sampled_from([None] * 4 + SOURCES)), draw(st.sampled_from(["compression"] * 4 + END_REASONS)),
            config(draw, parent), draw(st.sampled_from(TIMES[1:])), draw(st.sampled_from(TIMES)))


@st.composite
def histories(draw: st.DrawFn) -> list[Op]:
    """Sessions in any order, then any mix of further writes."""
    order = draw(st.permutations(range(len(IDS))))[:draw(st.integers(1, len(IDS)))]
    ops: list[Op] = [session(draw, at) for at in order]
    for _ in range(draw(st.integers(0, 20))):
        kind = draw(st.sampled_from(["session", "message", "message", "message", "end", "parent", "config",
                                     "source", "touch", "delete", "move", "unsay"]))
        ident = draw(st.sampled_from(IDS))
        match kind:
            case "session":
                ops.append(session(draw, IDS.index(ident)))
            case "message":
                ops.append((kind, ident, draw(st.sampled_from(TIMES[1:]))))
            case "end":
                ops.append((kind, ident, draw(st.sampled_from(END_REASONS))))
            case "parent":
                ops.append((kind, ident, draw(st.one_of(st.none(), st.sampled_from(IDS)))))
            case "config":
                ops.append((kind, ident, config(draw, draw(st.sampled_from(IDS)))))
            case "source":
                ops.append((kind, ident, draw(st.sampled_from(SOURCES)), draw(st.sampled_from([None, *SOURCES]))))
            case "touch":
                ops.append((kind, ident, draw(st.sampled_from(TIMES)), draw(st.sampled_from(TIMES[1:]))))
            case "delete":
                ops.append((kind, ident))
            case _:
                ops.append((kind, draw(st.integers(1, 12)), ident))
    return ops


def apply(conn: sqlite3.Connection, op: Op) -> None:
    match op:
        case ("session", ident, parent, source, created, reason, cfg, started, active):
            conn.execute("INSERT OR IGNORE INTO sessions (id, parent_session_id, source, created_source, end_reason,"
                         " model_config, started_at, last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (ident, None if parent == ident else parent, source, created, reason, cfg, started, active))
        case ("message", ident, at):
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', 'hi', ?)",
                         (ident, at))
        case ("end", ident, reason):
            conn.execute("UPDATE sessions SET end_reason = ? WHERE id = ?", (reason, ident))
        case ("parent", ident, parent):
            conn.execute("UPDATE sessions SET parent_session_id = ? WHERE id = ? AND id IS NOT ?",
                         (parent, ident, parent))
        case ("config", ident, cfg):
            conn.execute("UPDATE sessions SET model_config = ? WHERE id = ?", (cfg, ident))
        case ("source", ident, source, created):
            conn.execute("UPDATE sessions SET source = ?, created_source = ? WHERE id = ?", (source, created, ident))
        case ("touch", ident, active, started):
            conn.execute("UPDATE sessions SET last_activity_at = ?, started_at = ? WHERE id = ?",
                         (active, started, ident))
        case ("delete", ident):
            conn.execute("DELETE FROM messages WHERE session_id = ?", (ident,))
            conn.execute("DELETE FROM sessions WHERE id = ?", (ident,))
        case ("move", rowid, ident):
            conn.execute("UPDATE messages SET session_id = ? WHERE id = ?", (ident, rowid))
        case ("unsay", rowid, _):
            conn.execute("DELETE FROM messages WHERE id = ?", (rowid,))
        case _:
            raise AssertionError(op)


def has_ring(conn: sqlite3.Connection) -> bool:
    parent = dict(conn.execute("SELECT id, parent_session_id FROM sessions"))
    for start in parent:
        seen, at = set(), start
        while at in parent and at not in seen:
            seen.add(at)
            at = parent[at]
        if at in seen:
            return True
    return False


type Overlay = tuple[dict[str, str], dict[str, list[str]], dict[str, float | None]]


def overlay_answer(conn: sqlite3.Connection) -> Overlay:
    roots = {str(i): str(r) for i, r in conn.execute("SELECT id, lineage_root_id FROM sessions")}
    members = {root: [str(i) for (i,) in conn.execute(
        "SELECT id FROM sessions WHERE lineage_root_id = ? ORDER BY started_at, rowid", (root,))]
        for root in set(roots.values())}
    activity = {str(i): a for i, a in conn.execute(
        "SELECT id, lineage_activity_at FROM sessions WHERE lineage_root_id = id")}
    return roots, members, activity


def query_answer(conn: sqlite3.Connection) -> Overlay:
    """The same three answers from `hermes.store.lineage`, each through every form it offers."""
    ids = [str(i) for (i,) in conn.execute("SELECT id FROM sessions")]
    roots = {ident: lineage.root_of(conn, ident) or "" for ident in ids}
    walked = {str(i): str(r) for i, r in conn.execute(f"WITH RECURSIVE {lineage.WALK} SELECT id, root FROM lineage")}
    assert walked == roots, "the whole-table walk and root_of disagree"
    members = {root: lineage.members(conn, root) for root in set(roots.values())}
    for ident in ids:
        assert lineage.conversation(conn, ident) == members[roots[ident]]
        if roots[ident] != ident:
            assert lineage.members(conn, ident) == [], f"{ident} is no root but has members"
    grouped: dict[str, list[str]] = {}
    for root, ident in conn.execute(f"WITH RECURSIVE {lineage.members_walk('SELECT value FROM json_each(?)')}"
                                    " SELECT root, id FROM lineage_members", (json.dumps(list(members)),)):
        grouped.setdefault(str(root), []).append(str(ident))
    assert {r: sorted(m) for r, m in grouped.items()} == {r: sorted(m) for r, m in members.items()}
    activity = {root: lineage.activity(conn, root) for root in members}
    table = {str(r): a for r, a in conn.execute(
        f"WITH RECURSIVE {lineage.WALK}, {lineage.ACTIVITY} SELECT root, at FROM lineage_activity")}
    assert table == activity, "the whole-table activity and activity() disagree"
    assert lineage.root_of(conn, "nobody") is None and lineage.members(conn, "nobody") == []
    return roots, members, activity


RING = [("session", "s0", "s1", "cli", None, "compression", None, 100.0, None),
        ("session", "s1", "s0", "cli", None, "compression", None, 150.5, None),
        ("session", "s2", "s1", "cli", None, None, None, 220.0, 300.0),
        ("session", "s3", "s1", "cli", None, None, '{"_reset_from": "s1"}', 220.0, None),
        ("message", "s2", 300.0)]


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(histories())
@example(RING)
@example([("session", "s0", None, "cli", None, "compression", None, 100.0, None),
          ("session", "s1", "s0", "cli", None, None, '{"_reset_from": "s0"}', 150.5, None)])
@example([("session", "s1", "s0", "subagent", "subagent", None, '{"_delegate_from": "s5"}', 150.5, None),
          ("session", "s0", None, "cli", None, "compression", None, 100.0, 9e12),
          ("message", "s1", 220.0), ("end", "s1", "compression"),
          ("session", "s2", "s1", "subagent", "subagent", None, '{"_delegate_from": "s5"}', 220.0, None)])
def test_the_queries_answer_as_the_overlay(ops: list[Op]) -> None:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        conn.deserialize(overlay_file())
        ring = False
        for op in ops:
            apply(conn, op)
            ring = ring or has_ring(conn)
        mine = query_answer(conn)
        event(f"ring: {ring}")
        event(f"longest conversation: {max((len(m) for m in mine[1].values()), default=0)}")
        if not ring:
            assert mine == overlay_answer(conn), "differs from what the overlay's triggers kept"
        backfill(conn)
        assert mine == overlay_answer(conn), "differs from what the overlay's backfill derives"
    finally:
        conn.close()
