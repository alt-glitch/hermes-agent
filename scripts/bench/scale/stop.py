"""Stop every process whose environment names HERMES_HOME=<home>: what a run left behind (a desktop's backend, a
shared gateway `main`'s terminal UI starts with --idle-exit and that outlives it). The drivers call it before and
after each tree, so one tree's leftovers never serve, or lock, the next one's run; and drop the home's state.db from
the page cache, so each tree starts cold (`evict.py`)."""

import signal
import sqlite3
import sys
from pathlib import Path

import psutil
from evict import evict_home


def stop(home: Path) -> int:
    wanted = str(home.resolve())
    me = psutil.Process()
    spared = {me.pid, *(parent.pid for parent in me.parents())}  # a bench started with HERMES_HOME=<home> itself
    mine = []
    for process in psutil.process_iter():
        try:
            if process.environ().get("HERMES_HOME") == wanted and process.pid not in spared:
                process.send_signal(signal.SIGTERM)
                mine.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    _, alive = psutil.wait_procs(mine, timeout=10)
    for process in alive:
        process.kill()
    evict_home(home)  # the next run starts cold
    print(f"{home}: hermes indexes {indexes(home)}", file=sys.stderr)
    return len(mine)


def indexes(home: Path) -> list[str]:
    """This build's indexes present in the home's state.db: logged at every stop, so a run that drops one (another
    tree's migration, a rebuild of `messages`) is named by the stop that follows it."""
    db = home / "state.db"
    if not db.exists():
        return []
    conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    try:
        return [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'hermes_%' ORDER BY 1")]
    finally:
        conn.close()


if __name__ == "__main__":
    print(f"stopped {stop(Path(sys.argv[1]))}")
