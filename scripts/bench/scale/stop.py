"""Stop every process whose environment names HERMES_HOME=<home>: what a run left behind (a desktop's backend, a
shared gateway `main`'s terminal UI starts with --idle-exit and that outlives it). The drivers call it before and
after each tree, so one tree's leftovers never serve, or lock, the next one's run; and drop the home's state.db from
the page cache, so each tree starts cold (`evict.py`)."""

import signal
import sys
from pathlib import Path

import psutil
from evict import evict_home


def stop(home: Path) -> int:
    wanted = str(home.resolve())
    mine = []
    for process in psutil.process_iter():
        try:
            if process.environ().get("HERMES_HOME") == wanted and process.pid != psutil.Process().pid:
                process.send_signal(signal.SIGTERM)
                mine.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    _, alive = psutil.wait_procs(mine, timeout=10)
    for process in alive:
        process.kill()
    evict_home(home)  # the next run starts cold
    return len(mine)


if __name__ == "__main__":
    print(f"stopped {stop(Path(sys.argv[1]))}")
