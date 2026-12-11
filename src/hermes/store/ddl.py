"""Schema text: the objects a DDL file under `schema/` defines, and whether a stored definition is
the same object.

SQLite keeps each object's `CREATE` statement as written, so whether a file holds the current
shape of an index, trigger or view is a comparison of statement text, layout aside.
"""
from __future__ import annotations

import re
from functools import cache
from pathlib import Path

from hermes.store.db import statements

_CREATE = re.compile(r"CREATE (?:UNIQUE )?(?:VIRTUAL )?(?:TABLE|INDEX|TRIGGER|VIEW) (\w+)")


@cache
def definitions(schema: str) -> dict[str, str]:
    """Every object of `schema/<schema>` (`state.sql`) by name, as its statement text."""
    script = (Path(__file__).parent / "schema" / schema).read_text(encoding="utf-8")
    found: dict[str, str] = {}
    for statement in statements(script):
        match = _CREATE.match(statement)
        if match:
            found[match[1]] = statement.rstrip(";")
    return found


def _form(sql: str) -> str:
    """A definition with its layout whitespace taken out (the same object written with other spacing)."""
    return re.sub(r"\s*([(),])\s*", r"\1", " ".join(sql.split()))


def same(stored: str | None, wanted: str) -> bool:
    """Whether the stored definition *stored* (None: no such object) is *wanted*, layout aside."""
    return stored is not None and _form(stored) == _form(wanted)
