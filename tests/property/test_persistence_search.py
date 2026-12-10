"""Session search is total over user text: any query is parsed into quoted FTS5 strings joined by operators, so a
search never fails on syntax and never hides stored text behind an empty result; a lone surrogate in the query is
scrubbed where it enters; and a session scope of any size binds as one parameter.

Everything runs on real SQLite through the public store API. Every connection the store opens has
SQLITE_LIMIT_VARIABLE_NUMBER lowered to 999, the smallest limit a shipped SQLite build compiles in: the module wraps
``sqlite3.connect`` (the stdlib entry the store calls) so each new connection gets ``setlimit``, which is what such a
build would do, and no store code is replaced.
"""

from __future__ import annotations

import itertools
import re
import sqlite3
from typing import Any, NamedTuple
from unittest import mock

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from persistence import SessionId
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession

VARIABLE_LIMIT = 999
_real_connect = sqlite3.connect
_ids = itertools.count()
_BASE = settings(deadline=None, database=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def _limited_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
    conn = _real_connect(*args, **kwargs)
    conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, VARIABLE_LIMIT)
    return conn


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    from persistence_assembly import open_persistence, profile_scope

    with mock.patch.object(sqlite3, "connect", _limited_connect):
        store = open_persistence(profile_scope(home=tmp_path_factory.mktemp("search-home")), eager=True)
        yield store
        store.close()


class Row(NamedTuple):
    session_id: str
    message_id: int


def _store(db, *messages: tuple[str, str]) -> list[Row]:
    """A fresh session holding ``messages`` ((role, text)); one row per message."""
    sid = SessionId(f"s{next(_ids)}")
    db.sessions.create(NewSession(sid, "cli"))
    return [Row(sid, db.messages.append(sid, NewMessage(role, text, 1_700_000_000.0 + i, tool_name="t" if role == "tool" else None)))
            for i, (role, text) in enumerate(messages)]


def _hits(db, query: str, **kwargs: Any) -> list[int]:
    return [hit.message_id for hit in db.search.search_messages(query, **kwargs)]


# Query text weighted toward FTS5 syntax, operators of both cases, CJK runs, a zero-width space, lone surrogates,
# NUL, and arbitrary characters of every category.
_ATOMS = st.one_of(
    st.sampled_from([*'-.*%"\'`:^()+', " ", " ", "AND", "OR", "NOT", "NEAR", "and", "or", "not", "\u200b",
                     "\ud800", "\udfff", "\x00"]),
    st.sampled_from(["alpha", "beta", "x", "3", "rf", "env", "force", "ls", "漓江水", "桂林", "广西漓江", "前𠀀后", "Café"]),
    st.characters(exclude_categories=()),
)
QUERIES = st.lists(_ATOMS, max_size=12).map("".join)

# Text the old denylist sanitizer let through to MATCH: each raised inside the store and came back as "no results".
C01_QUERIES = ("--force", "rm -rf", ".env", "`ls`", "what is 3.", "OR*", "alpha AND AND beta", "alpha NOT NOT beta",
               "-quick", "quick.", "fox -brown", "\x00quick", "a OR NOT b", "NEAR(quick fox)", '"quick" "')
C12_QUERIES = ("\ud800", "alpha \udfff beta", '"\ud800"', "漓江水\ud800")


def _examples(*queries: str):
    def wrap(test):
        for query in reversed(queries):
            test = example(query=query)(test)
        return test
    return wrap


@settings(_BASE, max_examples=300)
@given(query=QUERIES)
@_examples(*C01_QUERIES, *C12_QUERIES)
def test_any_query_text_searches_without_error(db, query):
    # Any exception fails here: on a healthy store a search has no failure of its own to report.
    _hits(db, query)
    relaxed = db.search.any_term_query(query)
    if relaxed is not None:
        _hits(db, relaxed)
        # The session_search tool retries once with this text; it must not relax again.
        assert db.search.any_term_query(relaxed) is None


def _cjk_letter(ch: str) -> bool:
    cp = ord(ch)
    return ch.isalnum() and any(lo <= cp <= hi for lo, hi in (
        (0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0x20000, 0x2A6DF), (0x3040, 0x309F), (0x30A0, 0x30FF), (0xAC00, 0xD7AF)))


def _findable(query: str) -> bool:
    """The query holds a word every SQLite build can index: an ASCII letter-or-digit run that is no operator, or a
    CJK letter. (Letters newer than the tokenizer's Unicode tables are separators to it, so they are left out.)"""
    return any(w not in ("AND", "OR", "NOT") for w in re.findall(r"[A-Za-z0-9]+", query)) or any(map(_cjk_letter, query))


@settings(_BASE, max_examples=250)
@given(query=QUERIES)
@_examples("--force", "rm -rf", ".env", "`ls`", "what is 3.", "OR*", "alpha AND AND beta", "-quick", "quick.",
           "fox -brown", "\x00quick", "and", "alpha \udfff beta", "漓江水\ud800", '"!!!" AND alpha', "NEAR(quick fox)")
def test_stored_text_holding_the_query_words_is_found(db, query):
    # A query with NOT excludes text holding its words by design. A CJK query on the substring index cannot look up a
    # word under three characters, so an explicit AND with one matches nothing there (left as it was; see report).
    if not _findable(query) or "NOT" in query or ("AND" in query and any(map(_cjk_letter, query))):
        return
    # The stored copy holds every word in query order, so every phrase and prefix of the query is in it.
    (row,) = _store(db, ("user", query.replace("\x00", " ")))
    assert row.message_id in _hits(db, query, session_ids=[row.session_id]), query


@pytest.mark.parametrize("query", ["--force", "rm -rf", ".env", "`ls`", "git push --force", "edit .env", "push AND AND git"])
def test_the_reported_shell_line_is_found_by_its_flags_and_paths(db, query):
    (row,) = _store(db, ("user", "run git push --force then rm -rf build and edit .env with `ls` output"))
    assert _hits(db, query, session_ids=[row.session_id]) == [row.message_id]


# One query per route, each under a scope past the variable limit: the word index, the trigram index for CJK, the
# CJK substring scan, the tool-role scan, the Latin substring retry and the any-term retry.
ROUTES = (("scopeneedle", {}), ("漓江水域", {}), ("桂林", {}), ("toolneedle", {"role_filter": ["tool"]}),
          ("openeedl", {}), ("scopeneedle zzzabsent", {}))


@pytest.fixture(scope="module")
def scoped(db) -> tuple[list[Row], list[Row]]:
    texts = (("user", "scopeneedle 漓江水域 桂林"), ("tool", "toolneedle output"))
    return _store(db, *texts), _store(db, *texts)


@settings(_BASE, max_examples=12)
@given(extra=st.integers(0, 5000))
@example(extra=VARIABLE_LIMIT)
@example(extra=5000)
def test_a_session_scope_of_any_size_is_one_bound_parameter(db, scoped, extra):
    inside, outside = scoped
    absent = [f"absent-{i}" for i in range(extra)]
    for query, kwargs in ROUTES:
        expected = _hits(db, query, session_ids=[inside[0].session_id], **kwargs)
        assert expected and set(expected) <= {row.message_id for row in inside}, query
        assert _hits(db, query, session_ids=[*absent, inside[0].session_id], source_filter=["cli", *absent],
                     exclude_sources=absent, **kwargs) == expected, query
    assert _hits(db, "scopeneedle", session_ids=[*absent, outside[0].session_id]) == [outside[0].message_id]
