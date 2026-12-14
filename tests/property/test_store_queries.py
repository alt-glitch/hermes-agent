"""The session query (`hermes.store.queries.query`) answers as a plain model of the conversations does.

Bug classes (`notes/bugclasses/sqlite-persistence.md`):
- C08 several definitions of "a conversation": a row of the answer is a conversation (one per lineage, by the
  kernel's one rule, `hermes.store.lineage`), never a later segment; a filter on a segment's fact (model,
  provider, tool calls) holds for the conversation when any segment has it.
- C01 query text is never syntax: any text runs, and a stored message holding the text's words (the last one as
  a prefix of two letters or more) is found; when no word matches, three characters or more are found as a
  substring (`main`'s trigram fallback).
- C12 a lone surrogate in the text answers like any other text (no exception escapes).
Plus the page laws: paging with any limit lists every answer once, in the sort order, the same as one big page;
every highlighted range of a snippet covers a queried word.
"""

import json
import sqlite3
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.ids import SessionId
from hermes.core.units import EpochSeconds
from hermes.store import lineage, queries
from hermes.store.queries import (
    Active,
    Archived,
    Filter,
    HasToolCalls,
    Model,
    Pinned,
    Provider,
    QueryPage,
    SearchRole,
    SessionQuery,
    Sources,
    Started,
    query,
)
from hermes.store.sessions import open_state

WORDS = ["alpha", "alpine", "beta", "bet", "gamma", "deploy", "deployment", "x"]
SOURCES = ["cli", "telegram", "cron", "subagent", "tool"]
MODELS = ["m1", "m2"]
TIMES = [100.0, 150.0, 200.0, 250.0, 300.0]
ROLE_SETS: list[tuple[SearchRole, ...]] = [("user", "assistant"), ("user",), ("user", "assistant", "tool")]


@cache
def empty_file() -> bytes:
    """A fresh `state.db` as this build creates it (schema, triggers, both full-text indexes)."""
    with TemporaryDirectory() as home:
        database = open_state(Path(home))
        database.close()
        source = sqlite3.connect(Path(home) / "state.db")
        source.execute("PRAGMA journal_mode=DELETE")  # a WAL header cannot be deserialized into memory
        data = source.serialize()
        source.close()
    return data


@dataclass(frozen=True)
class Segment:
    ident: str
    source: str
    model: str
    started: float
    tools: int
    title: str | None
    pinned: bool
    archived: bool
    hidden: bool
    branched: bool          # carries a `_branched_from` marker naming its parent: a conversation of its own
    messages: tuple[tuple[str, str, float, bool], ...]  # role, text, time, active


@st.composite
def histories(draw: st.DrawFn) -> list[list[Segment]]:
    chains: list[list[Segment]] = []
    count = 0
    for _ in range(draw(st.integers(1, 4))):
        chain: list[Segment] = []
        for _ in range(draw(st.integers(1, 3))):
            ident = f"s{count}"
            count += 1
            texts = draw(st.lists(st.tuples(st.sampled_from(["user", "assistant", "tool"]),
                                            st.lists(st.sampled_from(WORDS), min_size=1, max_size=3).map(" ".join),
                                            st.sampled_from(TIMES), st.booleans()), max_size=3))
            title = draw(st.sampled_from([None, None, "Alpha plans", "beta notes"]))
            chain.append(Segment(ident, draw(st.sampled_from(SOURCES)), draw(st.sampled_from(MODELS)),
                                 draw(st.sampled_from(TIMES)), draw(st.sampled_from([0, 0, 2])),
                                 None if title is None else f"{title} {ident}", draw(st.booleans()),
                                 draw(st.sampled_from([False, False, True])),
                                 draw(st.sampled_from([False] * 5 + [True])),
                                 bool(chain) and draw(st.sampled_from([False, False, True])), tuple(texts)))
        chains.append(chain)
    return chains


def build(chains: list[list[Segment]]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.deserialize(empty_file())
    for chain in chains:
        for at, seg in enumerate(chain):
            parent = chain[at - 1].ident if at else None
            config = json.dumps({"_branched_from": parent}) if seg.branched else None
            ended = "compression" if at + 1 < len(chain) else None
            conn.execute(
                "INSERT INTO sessions (id, source, model, billing_provider, started_at, tool_call_count, title, pinned,"
                " archived, hidden, parent_session_id, end_reason, model_config, profile_name)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'default')",
                (seg.ident, seg.source, seg.model, f"p-{seg.model}", seg.started, seg.tools, seg.title, seg.pinned,
                 seg.archived, seg.hidden, parent, ended, config))
            for role, text, when, active in seg.messages:
                conn.execute("INSERT INTO messages (session_id, role, content, timestamp, active)"
                             " VALUES (?, ?, ?, ?, ?)", (seg.ident, role, text, when, int(active)))
    return conn


@dataclass(frozen=True)
class Conversation:
    root: Segment
    members: tuple[Segment, ...]
    activity: float


def conversations(conn: sqlite3.Connection, chains: list[list[Segment]]) -> list[Conversation]:
    by_id = {seg.ident: seg for chain in chains for seg in chain}
    found: list[Conversation] = []
    for ident, seg in by_id.items():
        if lineage.root_of(conn, SessionId(ident)) != ident:
            continue
        members = tuple(by_id[m] for m in lineage.members(conn, SessionId(ident)))
        found.append(Conversation(seg, members, lineage.activity(conn, SessionId(ident)) or 0.0))
    return found


def passes(conv: Conversation, item: Filter) -> bool:
    match item:
        case Sources(names, exclude):
            return (conv.root.source in names) != exclude
        case Model(name):
            return any(m.model == name for m in conv.members)
        case Provider(name):
            return any(f"p-{m.model}" == name for m in conv.members)
        case HasToolCalls(value):
            return any(m.tools > 0 for m in conv.members) == value
        case Archived(value):
            return conv.root.archived == value
        case Pinned(value):
            return conv.root.pinned == value
        case Active(since, until):
            return (since is None or conv.activity >= since) and (until is None or conv.activity < until)
        case Started(since, until):
            return (since is None or conv.root.started >= since) and (until is None or conv.root.started < until)
        case _:
            return True


def listed(conv: Conversation, filters: tuple[Filter, ...]) -> bool:
    if conv.root.hidden:
        return False
    if not any(isinstance(f, Sources) and not f.exclude for f in filters) and conv.root.source in ("subagent", "tool"):
        return False
    if not any(isinstance(f, Archived) for f in filters) and conv.root.archived:
        return False
    return all(passes(conv, f) for f in filters)


def word_hit(text: str, words: list[str]) -> bool:
    tokens = text.lower().split()
    *whole, last = words
    if not all(w in tokens for w in whole):
        return False
    return any(t.startswith(last) for t in tokens) if len(last) >= 2 else last in tokens


def text_hits(conv: Conversation, text: str, roles: tuple[str, ...], substring: bool) -> bool:
    for seg in conv.members:
        for role, body, _, active in seg.messages:
            if not active or role not in roles:
                continue
            if substring:
                if role != "tool" and seg.source not in ("cron", "subagent") and text.lower() in body.lower():
                    return True
            elif word_hit(body, text.split()):
                return True
    return text.lower() in (conv.root.title or "").lower()


filters_st = st.lists(st.one_of(
    st.builds(Sources, st.lists(st.sampled_from(SOURCES), min_size=1, max_size=2, unique=True).map(tuple),
              st.booleans()),
    st.builds(Model, st.sampled_from(MODELS)), st.builds(Provider, st.sampled_from([f"p-{m}" for m in MODELS])),
    st.builds(HasToolCalls, st.booleans()), st.builds(Archived, st.booleans()), st.builds(Pinned, st.booleans()),
    st.builds(Active, st.sampled_from([None, *TIMES]).map(lambda t: None if t is None else EpochSeconds(t)),
              st.sampled_from([None, *TIMES]).map(lambda t: None if t is None else EpochSeconds(t))),
    st.builds(Started, st.sampled_from([None, *TIMES]).map(lambda t: None if t is None else EpochSeconds(t)))),
    max_size=2).map(tuple)


def all_pages(conn: sqlite3.Connection, q: SessionQuery) -> list[QueryPage]:
    pages = [query(conn, q)]
    while (after := pages[-1].next) is not None:
        pages.append(query(conn, SessionQuery(text=q.text, roles=q.roles, filters=q.filters, sort=q.sort,
                                              limit=q.limit, after=after)))
        assert len(pages) < 50
    return pages


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(histories(), filters_st, st.sampled_from(["activity", "started"]), st.integers(1, 4), st.booleans())
# Three pinned conversations a page each: the pinned list (`queries._pinned`) must page from its cursor.
@example([[Segment(f"s{i}", "cli", "m1", 100.0 + 50 * i, 0, f"Alpha plans s{i}", True, False, False, False,
                   (("user", "alpha", 100.0 + 50 * i, True),))] for i in range(3)], (Pinned(True),), "activity", 1,
         True)
# s0 ties the cursor's activity (300) only by a message, its start far below: the message read must include the
# cursor's own activity, or the page settles on s2 before the stamp read reaches s0.
@example([[Segment(ident, "cli", "m1", started, 0, None, False, False, False, False, (("user", "alpha", at, True),))]
          for ident, started, at in (("s1", 200.0, 300.0), ("s0", 100.0, 300.0), ("s2", 250.0, 260.0),
                                     ("s3", 240.0, 250.0))], (), "activity", 1, True)
def test_listing_is_the_model_paged_in_order(chains: list[list[Segment]], filters: tuple[Filter, ...],
                                             sort: str, limit: int, indexed: bool) -> None:
    """Also with `hermes_messages_timestamp` (a fresh file has it; `main` can drop it) and a freshest-first read
    of two rows a chunk (every page of a large file: `queries._freshest_first`; pinned conversations read by
    their flag: `queries._pinned`), which must answer exactly what the whole-table query does."""
    conn = build(chains)
    if not indexed:
        conn.execute(f"DROP INDEX {queries.TIMESTAMP_INDEX}")
    else:
        conn.execute("UPDATE sessions SET last_activity_at = started_at + 3 WHERE rowid % 3 = 0")
        conn.execute("UPDATE sessions SET last_activity_at = -5 WHERE rowid % 7 = 0")
    chunk, start = queries.TOP_CHUNK, queries.TOP_FROM
    queries.TOP_CHUNK, queries.TOP_FROM = 2, 0
    try:
        check_listing(conn, chains, filters, sort, limit)
    finally:
        queries.TOP_CHUNK, queries.TOP_FROM = chunk, start


def check_listing(conn: sqlite3.Connection, chains: list[list[Segment]], filters: tuple[Filter, ...], sort: str,
                  limit: int) -> None:
    q = SessionQuery(filters=filters, sort="activity" if sort == "activity" else "started", limit=limit)
    pages = all_pages(conn, q)
    got = [row.session.id for page in pages for row in page.rows]
    model = [c for c in conversations(conn, chains) if listed(c, filters)]
    key = (lambda c: (c.activity, c.root.started, c.root.ident)) if sort == "activity" else (
        lambda c: (c.root.started, 0.0, c.root.ident))
    assert got == [c.root.ident for c in sorted(model, key=key, reverse=True)]
    assert all(len(page.rows) <= limit for page in pages)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(histories(), st.lists(st.sampled_from([*WORDS, "al", "dep", "lph", "a"]), min_size=1, max_size=2),
       st.sampled_from(ROLE_SETS), st.integers(1, 3))
@example([[Segment("s0", "cli", "m1", 100.0, 0, None, False, False, False, False,
                   (("user", "deploy alpha", 100.0, True),))]], ["dep"], ("user", "assistant"), 1)
# Two conversations only their titles match (s0's one message is not active), equally fresh: the first page
# listed them by start time, the cursor sought by id, and the second page lost one (the search now keys
# and seeks by (0, activity, id)).
@example([[Segment("s0", "cli", "m1", 150.0, 0, "Alpha plans s0", False, False, False, False,
                   (("user", "alpha", 100.0, False),)),
           Segment("s1", "cli", "m1", 100.0, 0, None, False, False, False, False, ())],
          [Segment("s2", "cli", "m1", 100.0, 0, "Alpha plans s2", False, False, False, False, ())]],
         ["alpha"], ("user", "assistant"), 1)
# Four title-only conversations a page each: the title list was read from its top on every page and cut there, so
# the third page found nothing (the cursor is now sought inside the title list's query).
@example([[Segment(f"s{i}", "cli", "m1", 100.0 + 50 * i, 0, f"Alpha plans s{i}", False, False, False, False, ())]
          for i in range(4)], ["alpha"], ("user", "assistant"), 1)
def test_search_finds_exactly_the_conversations_holding_the_words(chains: list[list[Segment]], words: list[str],
                                                                  roles: tuple[SearchRole, ...], limit: int) -> None:
    conn = build(chains)
    text = " ".join(words)
    pages = all_pages(conn, SessionQuery(text=text, roles=roles, limit=limit))
    seen = [row.session.id for page in pages for row in page.rows]
    whole = query(conn, SessionQuery(text=text, roles=roles, limit=queries.MAX_LIMIT))
    assert seen == [row.session.id for row in whole.rows]
    got = set(seen)
    assert len(got) == len(seen)
    convs = [c for c in conversations(conn, chains) if listed(c, ())]
    expected = {c.root.ident for c in convs if text_hits(c, text, roles, substring=False)}
    if pages[0].used == "substring":
        assert not expected
        expected = {c.root.ident for c in convs if text_hits(c, text, roles, substring=True)}
    assert got == expected
    for page in pages:
        for row in page.rows:
            assert row.match is not None
            for span in row.match.ranges:
                shown = row.match.snippet[span.start:span.end].lower()
                assert any(shown == w.lower() for w in [*text.split(), text])


@settings(max_examples=60, deadline=None)
@given(st.text(max_size=12))
@example("--force")
@example("rm -rf")
@example(".env")
@example('"unterminated')
@example("OR*")
@example("alpha AND AND beta")
@example("\ud800")
@example("NEAR(a b)")
def test_any_text_runs(text: str) -> None:
    conn = build([[Segment("s0", "cli", "m1", 100.0, 0, None, False, False, False, False,
                           (("user", "run git push --force then rm -rf build and edit .env", 100.0, True),))]])
    query(conn, SessionQuery(text=text))
