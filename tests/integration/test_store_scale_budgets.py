"""What one action of a person's sidebar or chat costs the store on a home of many sessions and long chats, as
budgets that do not move with the host's load: the statements an action runs, the SQLite virtual-machine steps
they take (a page that reads every conversation again grows with the home; a page here stays flat), and no full scan
of `messages` or its full-text tables. The scale benchmark (`scripts/bench/scale`, a 12,011-session home of
975k messages) measures the same actions in wall time on every surface; this is its fast, exact guard.

The home is written through the store's own write path (`insert_session` / `insert_message`, `SessionStore.end`
for `main`'s compression lineage), with half the sessions' activity stamps left behind their messages as `main`
leaves them (it appends without stamping). Budgets are two to three times what this build measures and below
what the queries this build replaced cost (both noted beside each budget, measured on this same home: the old
queries fail every step budget here, and on the 12,011-session home they cost hundreds of times more).
"""

import json
import re
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from hermes.core.ids import SessionId
from hermes.core.units import EpochSeconds
from hermes.store.catalog import Catalog
from hermes.store.db import READERS, Database
from hermes.store.queries import Archived, SessionQuery, pinned_first, query
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.session_rows import Before, Listing, MessageQuery, list_sessions, read_messages
from hermes.store.sessions import SessionFilter, SessionReader, SessionStore, insert_message, insert_session, open_state

SESSIONS = 6000     # past `queries.TOP_FROM`, where a list reads the freshest first
LONG = 1500         # rows in each of the three long chats (one of them two segments: `main`'s compression)
COMPRESSED = 40     # short conversations of three segments each (two compressions), recent enough to list
STEP = 100          # virtual-machine instructions per progress tick
FTS_CONFIG = re.compile(r"SELECT k, v FROM 'main'\.'\w+_fts\w*_config'")
END = 1_760_000_000.0


@dataclass(frozen=True)
class Cost:
    statements: int
    steps: int                       # SQLite VM instructions, in units of STEP
    repeated: int                    # the most any one statement shape ran (an N+1 shows here)
    scans: tuple[str, ...]           # full scans of messages or a full-text table
    every_session: tuple[str, ...] = ()   # full scans of `sessions` (a sidebar page reads its own rows, not these)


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


def build_home(folder: Path) -> Database:
    """The home every budget here assumes, in *folder* (also the server's home in `test_rpc_scale_budgets`)."""
    db = open_state(folder)
    store = SessionStore(db)

    def write(conn: sqlite3.Connection) -> None:
        for i in range(SESSIONS):
            _session(conn, f"s{i:05d}", END - 300 * 86400 + i * 9000.0, 2 + i % 5)
        _session(conn, "long-a", END - 40 * 86400, LONG)
        _session(conn, "long-b", END - 30 * 86400, LONG)

    db.write(write)
    ended = db.write(lambda conn: _session(conn, "long-c", END - 20 * 86400, LONG // 2))
    store.end(SessionId("long-c"), "compression", EpochSeconds(ended))
    db.write(lambda conn: _session(conn, "long-c2", ended + 1, LONG - LONG // 2, parent="long-c"))
    for i in range(COMPRESSED):  # titled at the root only: a listing shows the nearest titled segment's title
        at = END + 400 * 86400 + i * 600.0  # after every other conversation: the top of a listing
        for part, parent in ((0, None), (1, f"c{i:02d}-0"), (2, f"c{i:02d}-1")):
            ident = f"c{i:02d}-{part}"
            at = db.write(lambda conn, ident=ident, at=at, parent=parent: _session(conn, ident, at + 1, 3, parent))
            if part < 2:
                store.end(SessionId(ident), "compression", EpochSeconds(at))
        db.write(lambda conn, i=i: conn.execute("UPDATE sessions SET title = ? WHERE id = ?",
                                                (f"chat {i}", f"c{i:02d}-0")))
    # `main` appends without stamping: the stamp of every other session is its start, behind its messages.
    db.write(lambda conn: conn.execute("UPDATE sessions SET last_activity_at = started_at WHERE rowid % 2 = 0"))
    return db


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Database]:
    db = build_home(tmp_path_factory.mktemp("scale"))
    yield db
    db.close()


def _shape(sql: str) -> str:
    return re.sub(r"'(?:[^']|'')*'|\b\d+(?:\.\d+)?\b", "?", sql)


MESSAGES = r"messages|messages_fts\w*"


def full_scans(conn: sqlite3.Connection, sql: str, args: object, table: str) -> list[str]:
    """The tables matching *table* that *sql* reads row by row: read off the statement's program (`EXPLAIN`), where a
    cursor opened on a table's own b-tree, rewound to one end and stepped along it is a full scan. So an aliased table
    (`messages m`, which the query plan calls `SCAN m`) counts; a common table expression, an index, a lookup by rowid
    and a jump to the last row (`max(id)`) do not."""
    roots = {page: name for name, page in conn.execute("SELECT name, rootpage FROM sqlite_master WHERE type = 'table'")
             if re.fullmatch(table, name)}
    cursors: dict[int, str] = {}
    rewound: set[int] = set()
    stepped: set[int] = set()
    for _addr, opcode, p1, p2, *_ in conn.execute(f"EXPLAIN {sql}", args if isinstance(args, list | dict) else ()):
        if opcode == "OpenRead" and p2 in roots:
            cursors[p1] = roots[p2]
        elif opcode in ("Rewind", "Last"):
            rewound.add(p1)
        elif opcode in ("Next", "Prev"):
            stepped.add(p1)
    return [f"SCAN {cursors[c]}: {sql[:120]}" for c in sorted(cursors.keys() & rewound & stepped)]


def measure[T](db: Database, action: Callable[[], T]) -> tuple[Cost, T]:
    """Run *action* (which reads through *db* as a caller does) with a statement trace and a step counter on the
    connection its reads take: on one thread every read takes the reader the last one gave back (`Readers`)."""
    conn = db.read(lambda c: c)
    statements: list[str] = []
    steps = [0]

    def tick() -> int:
        steps[0] += 1
        return 0

    conn.set_trace_callback(statements.append)
    conn.set_progress_handler(tick, STEP)
    try:
        result = action()
    finally:
        conn.set_trace_callback(None)
        conn.set_progress_handler(None, 0)

    def plans(conn: sqlite3.Connection) -> tuple[tuple[str, ...], tuple[str, ...]]:
        scans, every_session = [], []
        for sql in statements:
            if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
                continue
            scans += full_scans(conn, sql, (), MESSAGES)
            every_session += full_scans(conn, sql, (), "sessions")
        return tuple(scans), tuple(every_session)

    # SQLite reports the full-text engine's own reads of its segment table as `-- ` lines: one per index segment,
    # not a statement the store runs; and the engine loads its one-row config table once per connection (a reader's
    # first search), in its own quoted form.
    statements = [sql for sql in statements if not sql.startswith("-- ") and not FTS_CONFIG.fullmatch(sql)]
    shapes = Counter(_shape(sql) for sql in statements)
    scans, every_session = db.read(plans)
    return Cost(len(statements), steps[0], max(shapes.values(), default=0), scans, every_session), result


SIDEBAR = SessionQuery(filters=(Archived(False),), limit=50)


def test_the_sidebars_first_page_reads_the_freshest_not_every_conversation(home: Database) -> None:
    cost, (rows, after) = measure(home, lambda: home.read(lambda conn: pinned_first(conn, SIDEBAR)))
    assert len(rows) == 50 and after is not None
    assert cost.scans == ()
    # One read of every session left: the pinned lookup (`pinned = 1` has no index; one comes with the store's
    # index builder). Finding the sessions with an untrusted stamp reads `main`'s activity index (was a full read
    # of `sessions` a page: 3-15 ms warm, 12,011 sessions).
    assert len(cost.every_session) <= 1, cost
    assert cost.steps <= 4_000, cost        # this build ~1,800; every conversation's activity: ~9,800
    assert cost.repeated <= 30, cost


def test_a_sidebar_with_pins_reads_its_pins_not_every_conversation(home: Database) -> None:
    """The first page holds every pinned conversation by activity: the pinned rows are read by their flag, not
    found by computing every conversation's activity and keeping the pinned ones."""
    pinned = ("s00010", "s00500", "s01000", "s02000", "long-a", "c03-0")  # c03-0: a compressed conversation's root
    marks = ",".join("?" * len(pinned))
    home.write(lambda conn: conn.execute(f"UPDATE sessions SET pinned = 1 WHERE id IN ({marks})", pinned))
    try:
        cost, (rows, after) = measure(home, lambda: home.read(lambda conn: pinned_first(conn, SIDEBAR)))
    finally:
        home.write(lambda conn: conn.execute(f"UPDATE sessions SET pinned = 0 WHERE id IN ({marks})", pinned))
    shown = [row.id for row in rows]
    assert set(shown[:len(pinned)]) == set(pinned) and len(shown) == len(pinned) + 50, shown
    assert after is not None
    assert cost.scans == ()
    # Steps are SQLite's instructions, not time: this build ~2,450; every conversation's activity ranked to find
    # the pins (the whole-table query): ~5,300 here, and it grows with the home.
    assert cost.steps <= 3_700, cost
    assert cost.repeated <= 30, cost


def test_a_deep_sidebar_page_costs_its_own_rows(home: Database) -> None:
    _, after = home.read(lambda conn: pinned_first(conn, SIDEBAR))
    for _ in range(30):
        _, after = home.read(lambda conn, a=after: pinned_first(conn, replace(SIDEBAR, after=a)))
    cost, (page, _) = measure(home, lambda: home.read(
        lambda conn: pinned_first(conn, replace(SIDEBAR, after=after))))
    assert len(page) == 50
    assert cost.scans == ()
    assert cost.every_session == (), cost
    assert cost.steps <= 4_000, cost        # this build ~1,600; the whole-table query: ~12,400 a page
    assert cost.repeated <= 30, cost


def test_a_search_keystroke_costs_its_page_not_every_session_it_matched(home: Database) -> None:
    # What the desktop's sidebar search sends on each keystroke (apps/desktop/src/sessions/search.ts).
    q = SessionQuery(text="deploy", sort="discovery", limit=50, filters=(Archived(False),))
    cost, page = measure(home, lambda: home.read(lambda conn: query(conn, q)))
    assert len(page.rows) == 50 and page.next is not None
    assert cost.scans == ()
    # One snippet per row shown (50) and a few statements per chunk of matches; this build 72 statements, at
    # most 50 of one shape. Walking the lineage once per matched session: 266 statements, 199 of one shape.
    # (The id and title matches read the sessions table once, O(sessions): ~16 ms a keystroke at 12,011.)
    assert cost.statements <= q.limit + 40 and cost.repeated <= q.limit, cost


def test_a_long_chat_opens_on_its_newest_page_and_pages_back_at_a_pages_cost(home: Database) -> None:
    catalog = Catalog(home)
    cost, (rows, more) = measure(home, lambda: catalog.messages(SessionId("long-c2"), before=None, limit=50))
    assert len(rows) == 50 and more
    assert cost.scans == ()
    assert cost.steps <= 300, cost          # this build ~110; grouping the whole conversation: ~790
    for _ in range(20):  # 1,000 rows back: 250 into the first segment (750 rows each)
        rows, more = catalog.messages(SessionId("long-c2"), before=rows[0].uid, limit=50)
    cost, (rows, more) = measure(home, lambda: catalog.messages(SessionId("long-c2"), before=rows[0].uid, limit=50))
    assert len(rows) == 50 and more
    assert cost.steps <= 300, cost          # this build ~65; grouping: ~930


def test_the_gateways_message_pages_read_each_segment_down_its_own_index(home: Database) -> None:
    cost, page = measure(home, lambda: read_messages(home, SessionId("long-c2"), MessageQuery(limit=50,
                                                                                                latest=True)))
    assert len(page.rows) == 50 and page.more
    assert cost.scans == ()
    assert cost.steps <= 100, cost          # this build ~30; sorting every row of the lineage: ~420
    oldest = page.rows[0]
    for _ in range(20):  # 1,000 rows back: 250 into the first segment (750 rows each)
        page = read_messages(home, SessionId("long-c2"), MessageQuery(limit=50, latest=True,
                                                                      bound=Before(oldest.id)))
        oldest = page.rows[0]
    cost, page = measure(home, lambda: read_messages(home, SessionId("long-c2"), MessageQuery(
        limit=50, latest=True, bound=Before(oldest.id))))
    assert len(page.rows) == 50
    assert cost.steps <= 100, cost          # this build ~20; sorting: ~210


def test_the_gateways_session_list_costs_a_fixed_number_of_statements_per_page(home: Database) -> None:
    """`GET /api/sessions` (the gateway's list, `main`'s offset paging): a page's statements do not grow with its rows
    or its depth. Each page reads the whole sessions table once, as `main`'s does, so the steps are not budgeted
    here; check.py times it on the scale fixture (budgets.json `GET /api/sessions`)."""
    for offset in (0, 1950):
        cost, rows = measure(home, lambda offset=offset: list_sessions(home, Listing(limit=50, offset=offset)))
        assert len(rows) == 50
        # This build: 9 statements on the first page (its pins and lineage), 3 below it; none repeated.
        assert cost.statements <= 12 and cost.repeated <= 2, (offset, cost)
        assert cost.scans == ()


def test_a_command_line_listing_costs_a_fixed_number_of_statements(home: Database) -> None:
    """`hermes sessions list --all --limit 2000`: every row's preview, and every compressed conversation shown at its
    live tip under its nearest title, without a statement per row."""
    reader = SessionReader(home)
    cost, rows = measure(home, lambda: reader.list_conversations(SessionFilter(), 2000))
    assert len(rows) == 2000
    compressed = {row.id: row for row in rows if row.id.endswith("-2")}
    assert len(compressed) == COMPRESSED and compressed["c07-2"].title == "chat 7"
    assert all(row.preview.startswith(row.id) for row in compressed.values())
    # This build: 45 statements; the most repeated pair (17 each) is the query service reading freshest first a
    # chunk at a time, which grows with the page, not the home. A preview per row and a chain walk per compressed
    # root ran 2,000 statements of one shape, then four per compressed conversation (main: 97 for 2,000 rows).
    assert cost.statements <= 90 and cost.repeated <= 30, cost
    assert cost.scans == ()


def _holding(db: Database, count: int) -> tuple[threading.Event, list[threading.Thread]]:
    """*count* reads of *db* in flight on threads of their own until the returned event is set: each stands for a
    long read (the desktop's context meter reads a chat's whole history when the chat opens)."""
    release = threading.Event()
    threads = []
    for _ in range(count):
        started = threading.Event()

        def long_read(conn: sqlite3.Connection, started: threading.Event = started) -> None:
            conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = 'long-a'").fetchone()
            started.set()
            release.wait(60)

        thread = threading.Thread(target=db.read, args=(long_read,))
        thread.start()
        assert started.wait(30), "a long read never began"
        threads.append(thread)
    return release, threads


def _answered_while_held[T](db: Database, held: int, action: Callable[[], T]) -> T:
    release, holders = _holding(db, held)
    answers: list[T] = []
    asking = threading.Thread(target=lambda: answers.append(action()))
    try:
        asking.start()
        asking.join(30)
        assert answers, f"the read waited for {held} read(s) in flight to finish"
    finally:
        release.set()
        for thread in (*holders, asking):
            thread.join(60)
    return answers[0]


def test_a_chat_page_does_not_wait_for_a_long_read_of_another_chat(home: Database) -> None:
    """A server reads one file from many threads: a chat's page answers while another read is still running, as
    `main`'s read pool serves it (8bef4ccb93 moved its listing, insights and a cold resume's transcript read off the
    store's mutex). With one connection under one lock, the page waited for the whole other read: on the scale
    fixture the desktop's open of a 3,631-row chat waited ~1 s behind its context meter's read of every row."""
    rows, more = _answered_while_held(home, 1, lambda: Catalog(home).messages(SessionId("long-b"), before=None,
                                                                             limit=50))
    assert len(rows) == 50 and more
    page, _ = _answered_while_held(home, 1, lambda: home.read(lambda conn: pinned_first(conn, SIDEBAR)))
    assert len(page) == 50


def test_a_read_with_every_reader_busy_still_answers(home: Database) -> None:
    """Past `READERS` reads in flight a read takes the writer's connection after a short wait, slower but never
    stuck behind them all (`main`'s _READ_POOL_WAIT_S fallback)."""
    count = _answered_while_held(home, READERS, lambda: home.read(
        lambda conn: conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]))
    assert count == SESSIONS + 4 + 3 * COMPRESSED


def test_the_fixture_is_what_the_budgets_assume(home: Database) -> None:
    sessions, messages = home.read(lambda conn: conn.execute(
        "SELECT (SELECT COUNT(*) FROM sessions), (SELECT COUNT(*) FROM messages)").fetchone())
    assert sessions == SESSIONS + 4 + 3 * COMPRESSED
    assert messages == SESSIONS * 4 + 3 * LONG + 9 * COMPRESSED  # 2 + i % 5 rows each: 4 on average
    assert json.dumps(home.read(lambda conn: [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE name LIKE 'hermes_%' ORDER BY 1")])) == \
        '["hermes_messages_session_uid", "hermes_messages_timestamp"]'
