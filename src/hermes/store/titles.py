"""Number conversation titles inside the transaction that reserves the new name."""

import re
import sqlite3

_NUMBERED = re.compile(r"^(.*?) #(\d+)$")


def next_title_in_lineage(conn: sqlite3.Connection, title: str) -> str:
    match = _NUMBERED.match(title)
    base = match[1] if match else title
    like = base.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + " #%"
    taken = [r[0] for r in conn.execute("SELECT title FROM sessions WHERE title = ? OR title LIKE ? ESCAPE '\\'",
                                        (base, like))]
    if not taken:
        return base
    numbers = [int(m[2]) for m in map(_NUMBERED.match, taken) if m]
    return f"{base} #{max([1, *numbers]) + 1}"
