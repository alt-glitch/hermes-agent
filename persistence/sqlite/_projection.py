"""The declared shape for a read-only connection on a store an older release left behind.

A reader never migrates, so a store no writable open has touched since an upgrade lacks the newer columns.
Rather than every query knowing which columns an older store may lack, the connection gets TEMP views named
like the tables (a temp object shadows ``main`` for unqualified names) that project the declared columns:
a missing column reads NULL, and the lineage columns are computed from the same continuation relation the
v36 triggers keep. Writable stores are migrated at open and never get a view.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from persistence.sqlite._schema_ddl import SCHEMA_SQL, SCHEMA_VERSION, _sql_session_last_active, continuation_edge_sql

_LINEAGE_COLUMNS = ("lineage_root_id", "lineage_activity_at")
# Queries name indexes of these tables (INDEXED BY), which a view cannot carry; they are read as they are.
_UNPROJECTABLE = frozenset({"messages", "state_meta"})


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _projected(column: str, declaration: str, live: set[str]) -> str:
    """The live column, else what an ``ALTER TABLE ADD COLUMN`` would have given the older rows: its default."""
    if column in live:
        return _quoted(column)
    default = re.search(r"DEFAULT (.+)$", declaration)
    return f"{default.group(1) if default else 'NULL'} AS {_quoted(column)}"


def _sessions_view_sql(declared: dict[str, str], live: set[str]) -> str:
    base = ", ".join(_projected(c, d, live) for c, d in declared.items() if c not in _LINEAGE_COLUMNS)
    return f"""CREATE TEMP VIEW sessions AS
WITH RECURSIVE base AS (SELECT {base} FROM main.sessions),
walk(id, root) AS (
    SELECT b.id, b.id FROM base b
    WHERE NOT EXISTS (SELECT 1 FROM base p WHERE p.id = b.parent_session_id AND {continuation_edge_sql('b', 'p')})
    UNION
    SELECT c.id, walk.root FROM walk JOIN base q ON q.id = walk.id JOIN base c ON c.parent_session_id = walk.id
    WHERE {continuation_edge_sql('c', 'q')}),
act(root, v) AS (SELECT walk.root, MAX({_sql_session_last_active('m')}) FROM walk JOIN base m ON m.id = walk.id
                 GROUP BY walk.root)
SELECT b.*, COALESCE(walk.root, b.id) AS lineage_root_id, act.v AS lineage_activity_at
FROM base b LEFT JOIN walk ON walk.id = b.id LEFT JOIN act ON act.root = b.id"""


def project_declared_shape(conn: sqlite3.Connection, home: Path) -> None:
    """Shadow each table ``conn``'s store holds with fewer columns than declared by a TEMP view of the declared
    shape. A store a writer of this schema version (or newer) has opened carries every declared column, since that
    open reconciles them, so it costs one read of the version."""
    from persistence.sqlite._schema import _parse_schema_columns

    try:
        row = conn.execute("SELECT MAX(version) FROM main.schema_version").fetchone()
    except sqlite3.OperationalError:
        row = None
    if row is not None and row[0] is not None and row[0] >= SCHEMA_VERSION:
        return
    for table, columns in _parse_schema_columns(SCHEMA_SQL, home).items():
        if table in _UNPROJECTABLE:
            continue
        live = {row[1] for row in conn.execute(f"PRAGMA main.table_info({_quoted(table)})")}
        if not live or live.issuperset(columns):
            continue
        if table == "sessions":
            conn.execute(_sessions_view_sql(columns, live))
            continue
        projection = ", ".join(_projected(c, d, live) for c, d in columns.items())
        conn.execute(f"CREATE TEMP VIEW {_quoted(table)} AS SELECT {projection} FROM main.{_quoted(table)}")
