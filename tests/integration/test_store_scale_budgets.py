"""What one action of a person's sidebar or chat costs the store on a home of many sessions and long chats, as
budgets that do not move with the host's load: the statements an action runs, the SQLite virtual-machine steps
they take (a page that reads every conversation again costs thousands of times its own rows), and no full scan
of `messages` or its full-text tables. The scale benchmark (`scripts/bench/scale`, a 12,011-session home of
975k messages) measures the same actions in wall time on every surface; this is its fast, exact guard.

The home is written through the store's own write path (`insert_session` / `insert_message`, `SessionStore.end`
for `main`'s compression lineage), with half the sessions' activity stamps left behind their messages as `main`
leaves them (it appends without stamping). Budgets are about twice what this build measures; the queries this
build replaced cost far more (noted beside each budget, measured on the same home).
"""

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from hermes.core.ids import SessionId
from hermes.store.catalog import Catalog
from hermes.store.db import Database
from hermes.store.queries import Archived, SessionQuery, pinned_first, query
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.session_rows import Before, MessageQuery, read_messages
from hermes.store.sessions import SessionStore, insert_message, insert_session, open_state

SESSIONS = 2600     # past `queries.TOP_FROM`, where a list reads the freshest first
LONG = 1500         # rows in each of the three long chats (one of them two segments: `main`'s compression)
STEP = 100          # virtual-machine instructions per progress tick
END = 1_760_000_000.0


@dataclass(frozen=True)
class Cost:
    statements: int
    steps: int                       # SQLite VM instructions, in units of STEP
    repeated: int                    # the most any one statement shape ran (an N+1 shows here)
    scans: tuple[str, ...]           # full scans of messages or a full-text table


def _record(ident: str, at: float, parent: str | None = None) -> SessionRecord:
    return SessionRecord(ident, "cli", "model-a", at, "/work", "default", None, "system prompt", "[]", "custom",
                         "http://127.0.0.1:1/v1", parent_session_id=parent)


def _session(conn: sqlite3.Connection, ident: str, at: float, rows: int, parent: str | None = None) -> float:
    insert_session(conn, _record(ident, at, parent))
    for n in range(rows):
        at += 30.0
        role = ("user", "assistant", "tool")[n % 3] if n else "user"
        text = f"{ident} marker{ident.replace('-', '')} turn {n} words about deploy and sqlite" if n % 3 != 2 \
            else "tool output " * 40
        insert_message(conn, ident, MessageRecord(role, text, at), None)
    return at


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Database]:
    db = open_state(tmp_path_factory.mktemp("scale"))
    store = SessionStore(db)

    def write(conn: sqlite3.Connection) -> None:
        for i in range(SESSIONS):
            _session(conn, f"s{i:05d}", END - 300 * 86400 + i * 9000.0, 2 + i % 5)
        _session(conn, "long-a", END - 40 * 86400, LONG)
        _session(conn, "long-b", END - 30 * 86400, LONG)

    db.write(write)
    ended = db.write(lambda conn: _session(conn, "long-c", END - 20 * 86400, LONG // 2))
    store.end("long-c", "compression", ended)
    db.write(lambda conn: _session(conn, "long-c2", ended + 1, LONG - LONG // 2, parent="long-c"))
    # `main` appends without stamping: the stamp of every other session is its start, behind its messages.
    db.write(lambda conn: conn.execute("UPDATE sessions SET last_activity_at = started_at WHERE rowid % 2 = 0"))
    yield db
    db.close()


def _shape(sql: str) -> str:
    return re.sub(r"'(?:[^']|'')*'|\b\d+(?:\.\d+)?\b", "?", sql)


def measure(db: Database, action: Callable[[sqlite3.Connection], object]) -> tuple[Cost, object]:
    def run(conn: sqlite3.Connection) -> tuple[Cost, object]:
        statements: list[str] = []
        steps = [0]

        def tick() -> int:
            steps[0] += 1
            return 0

        conn.set_trace_callback(statements.append)
        conn.set_progress_handler(tick, STEP)
        try:
            result = action(conn)
        finally:
            conn.set_trace_callback(None)
            conn.set_progress_handler(None, 0)
        scans = []
        for sql in statements:
            if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
                continue
            for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}"):
                if re.match(r"SCAN (messages|messages_fts\w*)\b(?! USING| VIRTUAL TABLE INDEX)", row[3]):
                    scans.append(f"{row[3]}: {sql[:120]}")
        shapes = Counter(_shape(sql) for sql in statements)
        return Cost(len(statements), steps[0], max(shapes.values(), default=0), tuple(scans)), result

    return db.read(run)


SIDEBAR = SessionQuery(filters=(Archived(False),), limit=50)


def test_the_sidebars_first_page_reads_the_freshest_not_every_conversation(home: Database) -> None:
    cost, (rows, after) = measure(home, lambda conn: pinned_first(conn, SIDEBAR))
    assert len(rows) == 50 and after is not None
    assert cost.scans == ()
    assert cost.steps <= 3_000, cost        # this build ~1,400; every conversation's activity: ~60,000
    assert cost.repeated <= 30, cost


def test_a_deep_sidebar_page_costs_its_own_rows(home: Database) -> None:
    rows, after = home.read(lambda conn: pinned_first(conn, SIDEBAR))
    for _ in range(30):
        rows, after = home.read(lambda conn, a=after: pinned_first(conn, replace(SIDEBAR, after=a)))
    cost, (page, _) = measure(home, lambda conn: pinned_first(conn, replace(SIDEBAR, after=after)))
    assert len(page) == 50
    assert cost.scans == ()
    assert cost.steps <= 3_000, cost        # this build ~1,300; the whole-table query: ~60,000 a page
    assert cost.repeated <= 30, cost


def test_a_search_keystroke_runs_a_fixed_number_of_statements(home: Database) -> None:
    q = SessionQuery(text="markers01234", sort="discovery", limit=50, filters=(Archived(False),))
    cost, page = measure(home, lambda conn: query(conn, q))
    assert [row.session.id for row in page.rows] == ["s01234"]
    assert cost.scans == ()
    assert cost.statements <= 40 and cost.repeated <= 4, cost   # lineage walked once per hit: one per session


def test_a_long_chat_opens_on_its_newest_page_and_pages_back_at_a_pages_cost(home: Database) -> None:
    catalog = Catalog(home)
    cost, (rows, more) = measure(home, lambda _: catalog.messages(SessionId("long-c2"), before=None, limit=50))
    assert len(rows) == 50 and more
    assert cost.scans == ()
    assert cost.steps <= 1_500, cost        # this build ~600; grouping the whole conversation: ~9,000
    for _ in range(30):  # into the first segment
        rows, more = catalog.messages(SessionId("long-c2"), before=rows[0].uid, limit=50)
    cost, (rows, more) = measure(home, lambda _: catalog.messages(SessionId("long-c2"), before=rows[0].uid, limit=50))
    assert len(rows) == 50 and more
    assert cost.steps <= 1_500, cost


def test_the_gateways_message_pages_read_each_segment_down_its_own_index(home: Database) -> None:
    cost, page = measure(home, lambda _: read_messages(home, SessionId("long-c2"), MessageQuery(limit=50,
                                                                                                latest=True)))
    assert len(page.rows) == 50 and page.more
    assert cost.scans == ()
    assert cost.steps <= 1_500, cost        # this build ~300; sorting every row of the lineage: ~10,000
    oldest = page.rows[0]
    for _ in range(30):  # into the first segment
        page = read_messages(home, SessionId("long-c2"), MessageQuery(limit=50, latest=True,
                                                                      bound=Before(oldest.id)))
        oldest = page.rows[0]
    cost, page = measure(home, lambda _: read_messages(home, SessionId("long-c2"), MessageQuery(
        limit=50, latest=True, bound=Before(oldest.id))))
    assert len(page.rows) == 50
    assert cost.steps <= 1_500, cost


def test_the_fixture_is_what_the_budgets_assume(home: Database) -> None:
    sessions, messages = home.read(lambda conn: conn.execute(
        "SELECT (SELECT COUNT(*) FROM sessions), (SELECT COUNT(*) FROM messages)").fetchone())
    assert sessions == SESSIONS + 4
    assert messages > SESSIONS * 4 + 3 * LONG
    assert json.dumps(home.read(lambda conn: [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE name LIKE 'hermes_%' ORDER BY 1")])) == \
        '["hermes_messages_timestamp", "hermes_messages_uid"]'
