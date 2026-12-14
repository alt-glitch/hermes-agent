"""Removing one attachment never deletes a file another attachment still names (`main` 08946095d0).

Two rows of `task_attachments` can name one stored file (a board `main` exported and imported, a card copied with
its files). `hermes kanban attach-rm` removes the row; the bytes go only with the last row that names them, so the
other card's attachment still opens.
"""

import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_writes import BoardWriter

HERMES = str(Path(sys.executable).parent / "hermes")


def _hermes(home: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home),
                                                                                 "NO_COLOR": "1"}
    done = subprocess.run([HERMES, *args], env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, (args, done.stdout, done.stderr)
    return done.stdout


def test_removing_one_of_two_attachments_that_share_a_file_keeps_the_file(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    store = open_board(home / "kanban.db")
    writer = BoardWriter(store.db)
    now = epoch_seconds(time.time())
    first, second = writer.create("design", now), writer.create("review", now)
    store.close()
    report = tmp_path / "report.txt"
    report.write_text("the findings\n")
    _hermes(home, "kanban", "attach", first, str(report))
    with sqlite3.connect(home / "kanban.db") as db:   # the second card names the same stored file, as main can
        key, stored = db.execute("SELECT id, stored_path FROM task_attachments WHERE task_id = ?", (first,)).fetchone()
        columns = [row[1] for row in db.execute("PRAGMA table_info(task_attachments)") if row[1] != "id"]
        db.execute(f"INSERT INTO task_attachments ({', '.join(columns)}) SELECT "
                   + ", ".join("?" if c == "task_id" else c for c in columns)
                   + " FROM task_attachments WHERE id = ?", (second, key))
    assert Path(stored).read_text() == "the findings\n"

    _hermes(home, "kanban", "attach-rm", str(key))
    assert Path(stored).read_text() == "the findings\n"
    assert "report.txt" in _hermes(home, "kanban", "attachments", second)
