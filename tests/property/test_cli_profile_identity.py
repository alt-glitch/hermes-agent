"""C12: one garbage cell in `state.db` never stops `hermes profile rename` or `delete` from settling the
profile's identity in every other row.

Hypothesis fills the root's `state.db` (a real v36 file) with sessions, routing entries and session
receipts that name the renamed profile, another profile, or nobody, in every shape a cell can take:
a JSON object (its strings drawn from all of Unicode, lone surrogates included, as JSON escapes),
JSON that is not an object, text that is not JSON, a BLOB, and bytes that are not UTF-8 stored as
TEXT. The verb runs through the real command entry. Afterwards every well-formed row that named the
old profile names the new one (rename) or is gone (delete's routing and heartbeats), every other
cell is byte-for-byte what it was, and the command exits 0.

Reproduced counterexample (main, 770108ef16): an origin stored as `{"profile": "work", "s": "\\ud800"}`
(valid JSON, ASCII only) decodes to a lone surrogate, the rewrite cannot encode it, and the whole
identity migration of that file rolls back: `⚠ Profile was renamed, but identity migration failed for
.../state.db: UnicodeEncodeError` and every `agent:work:*` route keeps pointing at a profile that no
longer exists (`@example` below).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.argv import scan
from hermes.cli.entry import run
from hermes.store.sessions import open_state

OLD, NEW, OTHER = "work", "job", "coder"
SURROGATE_ORIGIN = ("json", OLD, '{"profile": "work", "s": "\\ud800"}')

# A cell: (kind, owner, payload). The payload of a "json" cell is its text; the others are what they say.
texts = st.text(st.characters(codec=None), max_size=8)
json_cells = st.builds(lambda owner, extra: ("json", owner, json.dumps({"profile": owner, "s": extra})),
                       st.sampled_from([OLD, OTHER]), texts)
cells = st.one_of(
    json_cells,
    st.tuples(st.just("garbage"), st.none(), st.sampled_from(["not json", "[1, 2]", "7", "", "{"])),
    st.tuples(st.just("blob"), st.none(), st.binary(max_size=6)),
    st.tuples(st.just("bad-utf8"), st.none(), st.sampled_from([b"\xff\xfe", b"{\"profile\": \"work\xff\"}"])),
)
rows = st.lists(st.tuples(st.sampled_from([OLD, OTHER]), cells), min_size=1, max_size=6)


def sql_value(cell: tuple) -> tuple[str, object]:
    """The SQL expression and parameter that store *cell* as the user's file would hold it."""
    kind, _, payload = cell
    if kind == "bad-utf8":
        return "CAST(? AS TEXT)", payload
    return "?", payload


def seed(home: Path, entries: list[tuple[str, tuple]]) -> None:
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    for i, (owner, cell) in enumerate(entries):
        expr, value = sql_value(cell)
        key = f"agent:{owner}:telegram:dm:{i}"
        conn.execute(f"INSERT INTO sessions (id, source, session_key, profile_name, origin_json, started_at) "
                     f"VALUES (?, 'telegram', ?, ?, {expr}, 1.0)", (f"s{i}", key, owner, value))
        conn.execute(f"INSERT INTO gateway_routing VALUES ('', ?, {expr}, 1.0)", (key, value))
        conn.execute(f"INSERT INTO state_meta VALUES (?, {expr})", (f"gateway.api.binding.v1.{i}", value))
        conn.execute("INSERT INTO gateway_heartbeats VALUES (?, 1, 1.0, 1.0, ?, '')", (f"b{i}", owner))
    conn.close()


def dump(db: Path) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(db)
    conn.text_factory = bytes
    try:
        queries = {"sessions": "SELECT id, session_key, profile_name, origin_json FROM sessions ORDER BY id",
                   "routing": "SELECT session_key, entry_json FROM gateway_routing ORDER BY session_key",
                   "receipts": "SELECT key, value FROM state_meta WHERE key GLOB 'gateway.api.*' ORDER BY key",
                   "heartbeats": "SELECT backend_id, profile FROM gateway_heartbeats ORDER BY backend_id"}
        return {name: conn.execute(sql).fetchall() for name, sql in queries.items()}
    finally:
        conn.close()


def renamed(value: object) -> object:
    """What rename makes of one well-formed JSON object cell naming the old profile."""
    assert isinstance(value, bytes)
    payload = json.loads(value)
    payload["profile"] = NEW
    return payload


def hermes(argv: list[str], environ: dict[str, str]) -> tuple[int, str]:
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        return run(scan(argv), environ), err.getvalue()


def check_rename(before: dict, after: dict, entries: list[tuple[str, tuple]]) -> None:
    routes_before = {k.rsplit(b":", 1)[1]: v for k, v in before["routing"]}
    routes = {k.rsplit(b":", 1)[1]: (k, v) for k, v in after["routing"]}
    for i, (owner, cell) in enumerate(entries):
        sid, key, profile, origin = after["sessions"][i]
        moved = NEW if owner == OLD else owner
        assert (profile, key) == (moved.encode(), f"agent:{moved}:telegram:dm:{i}".encode()), sid
        if cell[0] == "json" and cell[1] == OLD:
            assert json.loads(origin) == renamed(before["sessions"][i][3])  # moved; nothing else in it changed
        else:
            assert origin == before["sessions"][i][3]  # another owner's, or garbage: untouched
        route_key, entry = routes[str(i).encode()]
        assert route_key == f"agent:{moved}:telegram:dm:{i}".encode()
        if cell[0] == "json":  # an entry is re-written whole; its `profile` is not an origin's: kept
            assert json.loads(entry) == json.loads(routes_before[str(i).encode()])
        else:
            assert entry == routes_before[str(i).encode()]
    assert after["receipts"] == before["receipts"]  # no route, entry or policy in them: nothing to move
    assert [r for r in after["heartbeats"] if r[1] == OLD.encode()] == []


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(entries=rows, verb=st.sampled_from(["rename", "delete"]))
@example(entries=[(OLD, SURROGATE_ORIGIN)], verb="rename")
def test_garbage_cells_never_stop_identity_settlement(entries: list[tuple[str, tuple]], verb: str) -> None:
    case = Path(tempfile.mkdtemp(prefix="c12-", dir=os.environ.get("C12_TMP")))
    try:
        root, account = case / "h", case / "u"
        (root / "profiles" / OLD).mkdir(parents=True)
        account.mkdir()
        (root / "profiles" / OLD / "config.yaml").write_text("model: m\n")
        seed(root, entries)
        before = dump(root / "state.db")
        environ = {"HOME": str(account), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
        argv = ["profile", "rename", OLD, NEW] if verb == "rename" else ["profile", "delete", OLD, "-y"]
        code, err = hermes(argv, environ)
        assert (code, err) == (0, "")
        after = dump(root / "state.db")
        if verb == "rename":
            check_rename(before, after, entries)
        else:
            assert after["sessions"] == before["sessions"] and after["receipts"] == before["receipts"]
            assert all(not r[0].startswith(f"agent:{OLD}:".encode()) for r in after["routing"])
            assert [r for r in after["heartbeats"] if r[1] == OLD.encode()] == []
    finally:
        shutil.rmtree(case, ignore_errors=True)
