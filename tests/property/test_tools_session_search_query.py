"""C01: no query the model writes makes session search fail or silently miss a message holding it.

Any string, weighted toward the characters FTS5's grammar gives meaning (`-.*%"'`:^()+`, the
operators, CJK, a zero-width space), is stored as a user message in a fresh `state.db`; the same
string is then searched through the tool. The call must answer (never raise, never an error), and
whenever the string holds at least one word and no NOT, the message must be found. Baseline
counterexamples (`main`'s `_sanitize_fts5_query`, notes/bugclasses/sqlite-persistence.md C01):
`--force` (fts5 syntax error near "-"), `rm -rf` (no such column: rf), `.env`, a backticked word,
`what is 3.`, `OR*` and `alpha AND AND beta` all reached `except OperationalError: return []` and
answered "no matching sessions"; a lone surrogate raised out of the search.
"""

import json
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.store import open_state
from hermes.tools.knowledge.session_search.search import session_search
from hermes.tools.registry.types import ConversationState, ToolContext

_SPECIAL = [*"-.*%\"'`:^()+{}[]<>,;!?$=\\/#&|~_@", "\u200b", "\u00a0", "\t"]
_WORDS = ["AND", "OR", "NOT", "NEAR", "and", "or", "deploy", "x", "3", "v2.1", "naïve", "数据库", "迁移", "日本"]
_pieces = st.one_of(st.sampled_from(_SPECIAL), st.sampled_from(_WORDS), st.text(min_size=1, max_size=6),
                    st.text(alphabet=st.characters(codec="utf-8"), min_size=1, max_size=3))
queries = st.lists(_pieces, max_size=8).map(lambda parts: "".join(
    p if p in _SPECIAL else f" {p} " if p.isupper() else p for p in parts))


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("template")
    open_state(path).close()
    conn = sqlite3.connect(path / "state.db", isolation_level=None)
    conn.execute("INSERT INTO sessions (id, source, model, started_at) VALUES ('s1', 'cli', 'm', 1780000000.0)")
    conn.close()
    return path / "state.db"


def _search(template: Path, document: str, query: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="c01-") as tmp:
        shutil.copy(template, Path(tmp) / "state.db")
        conn = sqlite3.connect(Path(tmp) / "state.db", isolation_level=None)
        conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s1', 'user', ?, ?)",
                     (document, 1780000001.0))
        conn.close()
        home = Home.at(tmp)
        ctx = ToolContext(home=home, cwd=Path(tmp), environ={}, config=ConfigStore(home.path).load(lookup={}.get),
                          session_id="asker", platform="cli", state=ConversationState())
        return json.loads(session_search({"query": query}, ctx))


def _has_word(text: str) -> bool:
    return any(unicodedata.category(ch)[0] in "LN" for ch in text)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(query=queries)
@example(query="\x00迁移")
@example(query="0\x000")  # found by the pooled shuffled run (seed 1211): a NUL inside a word
@example(query="--force")
@example(query="rm -rf")
@example(query=".env")
@example(query="`ls`")
@example(query="what is 3.")
@example(query="OR*")
@example(query="alpha AND AND beta")
@example(query="alpha NOT NOT beta")
@example(query="TODO: fix")
@example(query="abc\ud800def")
def test_any_query_answers_and_finds_the_message_holding_it(template: Path, query: str) -> None:
    # What SQLite can store and FTS5 can index of it: FTS5 ends a token stream at a NUL.
    document = query.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")
    result = _search(template, document, query)
    assert result.get("success") is True, result
    units = re.findall(r'[^\s"]+', document)
    if any(_has_word(u) and u not in ("AND", "OR") for u in units) and "NOT" not in units:
        assert [r["match_message_id"] for r in result["results"]] == [1], (query, result)
