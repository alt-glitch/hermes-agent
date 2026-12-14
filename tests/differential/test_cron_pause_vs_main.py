"""`hermes pause` holds the scheduler as `main` holds it: one due `no_agent` script job, `hermes cron tick` run by
each build's own command on its own copy of one home (`main`'s through `b.sh` with its interpreter).

While the emergency stop is engaged a tick runs nothing that falls due (`main`'s tick returns before dispatch:
cron/scheduler_tick.py, 5db1b72b1f); after `hermes resume` the next tick runs the job once. (A run a person asks
for is an operator's override `main` runs at once even while paused; this build queues it for the scheduler and
takes it while paused: `tests/integration/test_cron_pause.py`. Without a gateway this build refuses `hermes cron
run`, where `main` runs it in the CLI: a cron gap, reported to the lead.)
"""

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from main_tree import launcher, requires_main, venv

pytestmark = [pytest.mark.platforms("linux"), requires_main]

OURS = str(Path(sys.executable).parent / "hermes")


def _run(side: str, home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    if side == "main":
        env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(home)}
        argv = [str(launcher()), str(venv() / "bin" / "hermes"), *args]
    else:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home)}
        argv = [OURS, *args]
    return subprocess.run(argv, env=env | {"HOME": str(home.parent / "user"), "TZ": "UTC"}, cwd=home,
                          capture_output=True, text=True, timeout=300, check=False)


def _home(root: Path) -> tuple[Path, str]:
    """A home `main` made: one recurring no_agent script job, already due."""
    home = root / "home"
    (root / "user").mkdir(parents=True)
    (home / "scripts").mkdir(parents=True)
    (home / "scripts" / "mark.sh").write_text('echo ran >> "$(dirname "$0")/../marks.txt"\necho marked\n')
    made = _run("main", home, "cron", "create", "every 1h", "--script", "mark.sh", "--no-agent", "--name", "marker",
                "--deliver", "local")
    assert made.returncode == 0, made.stderr[-2000:]
    jobs = json.loads((home / "cron" / "jobs.json").read_text())
    entries = jobs["jobs"] if isinstance(jobs, dict) else jobs
    due = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    for job in entries:
        job["next_run_at"] = due
    (home / "cron" / "jobs.json").write_text(json.dumps(jobs, indent=2))
    return home, entries[0]["id"]


def _marks(home: Path) -> int:
    path = home / "marks.txt"
    return len(path.read_text().splitlines()) if path.exists() else 0


def test_a_paused_tick_runs_nothing_and_the_next_after_resume_runs_the_job(tmp_path: Path) -> None:
    home, _job = _home(tmp_path / "base")
    seen: dict[str, list[int]] = {}
    for side in ("main", "ours"):
        mine = tmp_path / side / "home"
        shutil.copytree(home, mine)
        (tmp_path / side / "user").mkdir()
        assert _run(side, mine, "pause", "--reason", "maintenance").returncode == 0
        assert (mine / "ESTOP").exists()
        held = _run(side, mine, "cron", "tick")
        counts = [held.returncode, _marks(mine)]
        assert _run(side, mine, "resume").returncode == 0
        ran = _run(side, mine, "cron", "tick")
        counts += [ran.returncode, _marks(mine)]
        seen[side] = counts
    assert seen["ours"] == seen["main"] == [0, 0, 0, 1]
