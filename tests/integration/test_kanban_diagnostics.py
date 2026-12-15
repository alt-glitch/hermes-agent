"""A card a person finishes stops asking for attention (`main` 5829fe1378).

A worker that crashed on a card again and again leaves it flagged in `hermes kanban show` ("Agent failure x3":
the dispatcher's repeated-failure diagnostic). A person then fixes it by hand and completes it (`kanban
complete`, the desktop's drag to done): no run ends, so the failure count stays as the workers left it. `main`
kept flagging the finished card "needs attention" forever; done means done, and the history stays in the log.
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


def test_a_card_finished_by_hand_is_no_longer_flagged_for_its_old_failures(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    store = open_board(home / "kanban.db")
    task = BoardWriter(store.db).create("flaky migration", epoch_seconds(time.time()), assignee="builder")
    store.close()
    with sqlite3.connect(home / "kanban.db") as db:   # what three crashed worker runs leave on the card
        db.execute("UPDATE tasks SET consecutive_failures = 3, last_failure_error = 'worker crashed' WHERE id = ?",
                   (task,))

    before = _hermes(home, "kanban", "show", task)
    assert "Diagnostics (" in before and "x3: worker crashed" in before, before

    _hermes(home, "kanban", "complete", task, "--summary", "fixed by hand")
    after = _hermes(home, "kanban", "show", task)
    assert "done" in after
    assert "Diagnostics (" not in after and "worker crashed" not in after.split("Body:")[0], after


def test_a_card_main_finished_by_hand_is_not_flagged_after_the_upgrade(tmp_path: Path) -> None:
    """`main`'s manual done ended no run and kept the workers' failure count on the card; a board it left opens here
    with that count still on a finished card, which must read as finished, not as needing attention."""
    home = tmp_path / "home"
    home.mkdir()
    store = open_board(home / "kanban.db")
    task = BoardWriter(store.db).create("flaky migration", epoch_seconds(time.time()), assignee="builder")
    store.close()
    with sqlite3.connect(home / "kanban.db") as db:
        db.execute("UPDATE tasks SET status = 'done', consecutive_failures = 3, last_failure_error = 'worker crashed',"
                   " result = 'fixed by hand', completed_at = ? WHERE id = ?", (int(time.time()), task))
    shown = _hermes(home, "kanban", "show", task)
    assert "done" in shown
    assert "Diagnostics (" not in shown, shown
