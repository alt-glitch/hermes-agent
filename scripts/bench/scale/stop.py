"""Stop every process whose environment names HERMES_HOME=<home> (the backend a desktop run started)."""

import signal
import sys
from pathlib import Path

import psutil

home = str(Path(sys.argv[1]).resolve())
mine = []
for process in psutil.process_iter():
    try:
        if process.environ().get("HERMES_HOME") == home and process.pid != psutil.Process().pid:
            process.send_signal(signal.SIGTERM)
            mine.append(process)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        continue
_, alive = psutil.wait_procs(mine, timeout=10)
for process in alive:
    process.kill()
print(f"stopped {len(mine)}")
