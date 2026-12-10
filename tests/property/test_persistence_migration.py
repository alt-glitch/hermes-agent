"""Stores left by older releases open, migrate and read under this build.

C04: a data backfill that cannot finish never lets the version stamp pass it, and one malformed row cannot keep a
store from reaching the current version. C03: a read-only handle on a store no writable open has migrated yet
reads it through the declared shape, never failing on a column the older release did not have.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st


@pytest.fixture(scope="module")
def template_home(tmp_path_factory) -> Path:
    from persistence_assembly import open_persistence, profile_scope

    home = tmp_path_factory.mktemp("migration-template")
    open_persistence(profile_scope(home=home), eager=True).close()
    return home


def _fresh_home(template: Path, root: Path) -> Path:
    home = Path(root)
    home.mkdir(parents=True, exist_ok=True)
    for stale in home.glob("state.db*"):
        stale.unlink()
    shutil.copy(template / "state.db", home / "state.db")
    return home


CONFIGS = st.sampled_from(['{"model": "m"}', "{}", None, "not json {", "[1]", '{"_delegate_from": ""}'])


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow,
                                                                  HealthCheck.function_scoped_fixture])
@given(configs=st.lists(CONFIGS, min_size=1, max_size=6))
@example(configs=['{"model": "m"}', "not json {"])
def test_a_malformed_row_neither_blocks_nor_skips_the_v16_backfill(template_home, tmp_path_factory, configs) -> None:
    """At v15 a subagent run's row lacks its ``_delegate_from`` tag. After the upgrade every row whose config is a
    JSON object carries its parent's id, a malformed row is left as it was, and the store is current."""
    from persistence.sqlite._schema_ddl import SCHEMA_VERSION
    from persistence_assembly import open_persistence, profile_scope

    home = _fresh_home(template_home, tmp_path_factory.mktemp("c04"))
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("INSERT INTO sessions (id, source, started_at) VALUES ('parent', 'cli', 1750000000.0)")
    for i, cfg in enumerate(configs):
        conn.execute("INSERT INTO sessions (id, source, started_at, parent_session_id, model_config)"
                     " VALUES (?, 'cli', 1750000000.0, 'parent', ?)", (f"child{i}", cfg))
    conn.execute("UPDATE schema_version SET version = 15")
    conn.close()

    open_persistence(profile_scope(home=home), eager=True).close()

    conn = sqlite3.connect(home / "state.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION
    for i, cfg in enumerate(configs):
        stored = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (f"child{i}",)).fetchone()[0]
        try:
            parsed = json.loads(cfg) if cfg is not None else {}
        except ValueError:
            assert stored == cfg
            continue
        if isinstance(parsed, dict):
            assert json.loads(stored).get("_delegate_from") in ("parent", ""), (cfg, stored)
        else:
            assert json.loads(stored) == parsed


# -- C03: read-only handles on stores no writer has migrated -------------------------------------------------------

def _legacy_copy(template: Path, home: Path, dropped: list[str]) -> None:
    """``home``'s store as a release without the ``dropped`` sessions columns left it: the table rebuilt without
    them, and every index, trigger and view that names them gone, as they were never created."""
    _fresh_home(template, home)
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    columns = [row[1] for row in conn.execute("PRAGMA table_info(sessions)") if row[1] not in dropped]
    dependents = conn.execute(
        "SELECT type, name FROM sqlite_master WHERE type IN ('index', 'trigger', 'view') AND sql IS NOT NULL"
        " AND (" + " OR ".join("sql LIKE ?" for _ in dropped) + ")", [f"%{c}%" for c in dropped]).fetchall()
    for kind, name in dependents:
        conn.execute(f'DROP {kind.upper()} IF EXISTS "{name}"')
    cols = ", ".join(f'"{c}"' for c in columns)
    conn.executescript(f"""
        PRAGMA foreign_keys = OFF;
        PRAGMA legacy_alter_table = ON;
        CREATE TABLE sessions_old AS SELECT {cols} FROM sessions;
        DROP TABLE sessions;
        ALTER TABLE sessions_old RENAME TO sessions;
        UPDATE schema_version SET version = 35;
    """)
    conn.close()


LATER_COLUMNS = ("lineage_root_id", "lineage_activity_at", "created_source", "project_id", "tool_pin",
                 "prompt_cache_clock", "fork_after_row_id", "last_read_at", "hidden", "pinned")


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow,
                                                                  HealthCheck.function_scoped_fixture])
@given(dropped=st.lists(st.sampled_from(LATER_COLUMNS), min_size=1, max_size=4, unique=True))
@example(dropped=["lineage_root_id", "lineage_activity_at"])
def test_a_reader_lists_and_loads_an_unmigrated_store(template_home, tmp_path_factory, dropped) -> None:
    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import NewSession, SessionId, SessionOrder, SessionQuery, SessionWindow
    from persistence_assembly import open_persistence, open_persistence_reader, profile_scope

    seed = tmp_path_factory.mktemp("c03-seed")
    store = open_persistence(profile_scope(home=seed), eager=True)
    try:
        store.sessions.create(NewSession(session_id="root", source="cli", model="m"))
        store.messages.append_batch("root", [NewMessage(role="user", content="hello there", timestamp=1750000000.0)])
    finally:
        store.close()

    home = tmp_path_factory.mktemp("c03")
    _legacy_copy(seed, home, dropped)
    with open_persistence_reader(home / "state.db") as reader:
        listed = reader.sessions.list_sessions(SessionQuery(order=SessionOrder.LAST_ACTIVE), SessionWindow(limit=5))
        assert [entry.session.session_id for entry in listed] == ["root"]
        assert reader.sessions.get(SessionId("root")) is not None
    conn = sqlite3.connect(home / "state.db")
    assert not set(dropped) & {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}, "a reader migrated"
