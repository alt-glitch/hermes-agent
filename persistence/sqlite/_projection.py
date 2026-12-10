"""The declared shape for a read-only connection on a store an older release left behind.

A reader never migrates, so a store no writable open has touched since an upgrade lacks the newer columns.
Rather than every query knowing which columns an older store may lack, the connection gets TEMP views named
like the tables (a temp object shadows ``main`` for unqualified names) that project the declared columns:
a missing column reads NULL, and the lineage columns are computed from the same continuation relation the
v36 triggers keep. Writable stores are migrated at open and never get a view.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from persistence.sqlite._schema_ddl import SCHEMA_SQL, _sql_session_last_active, continuation_edge_sql

_LINEAGE_COLUMNS = ("lineage_root_id", "lineage_activity_at")


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sessions_view_sql(declared: list[str], live: set[str]) -> str:
    base = ", ".join(_quoted(c) if c in live else f"NULL AS {_quoted(c)}" for c in declared
                     if c not in _LINEAGE_COLUMNS)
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
    shape. A store a v36+ writer has opened carries every declared column (its open reconciles them), so it
    costs one ``table_info``."""
    from persistence.sqlite._schema import _parse_schema_columns

    if "lineage_root_id" in {row[1] for row in conn.execute("PRAGMA main.table_info(sessions)")}:
        return
    for table, columns in _parse_schema_columns(SCHEMA_SQL, home).items():
        live = {row[1] for row in conn.execute(f"PRAGMA main.table_info({_quoted(table)})")}
        if not live or live.issuperset(columns):
            continue
        if table == "sessions":
            conn.execute(_sessions_view_sql(list(columns), live))
            continue
        projection = ", ".join(_quoted(c) if c in live else f"NULL AS {_quoted(c)}" for c in columns)
        conn.execute(f"CREATE TEMP VIEW {_quoted(table)} AS SELECT {projection} FROM main.{_quoted(table)}")
