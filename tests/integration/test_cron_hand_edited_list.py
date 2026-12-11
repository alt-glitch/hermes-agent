"""`hermes cron list` on a hand-edited `jobs.json`: the healthy jobs are listed as before, an entry the
scheduler will not run is listed as unreadable with the field and why, and a field read as unset is
named under its job (CRON-4). The real `hermes` process, a real home."""
import json
import os
import subprocess
import sys
from pathlib import Path

HERMES = str(Path(sys.executable).parent / "hermes")


def _job(job_id: str, **extra: object) -> dict:
    return {"id": job_id, "name": job_id, "prompt": "p", "schedule": {"kind": "interval", "minutes": 5,
            "display": "every 5m"}, "schedule_display": "every 5m", "repeat": {"times": None, "completed": 0},
            "enabled": True, "state": "scheduled", "created_at": "2026-12-11T09:00:00+00:00",
            "next_run_at": "2026-12-11T09:05:00+00:00", "deliver": "local", **extra}


def test_unreadable_and_ignored_fields_are_shown(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "cron").mkdir(parents=True)
    jobs = [_job("aaaaaaaa0001"), _job("bbbbbbbb0001", schedule={"kind": "interval", "minutes": "soon"}),
            _job("cccccccc0001", repeat=[1, 2], workdir=5), "not a job"]
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    env = {"HERMES_HOME": str(home), "TZ": "UTC", "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "NO_COLOR": "1"}
    run = subprocess.run([HERMES, "cron", "list"], capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60)
    assert run.returncode == 0, run.stderr
    out = run.stdout
    assert "aaaaaaaa0001 [active]" in out
    assert "bbbbbbbb0001 [unreadable]" in out and "Not scheduled: schedule: interval minutes" in out
    assert "entry 4 [unreadable]" in out and "the entry is text, not an object" in out
    listed = out[out.index("cccccccc0001 [active]"):]
    assert "⚠ jobs.json: repeat: is a list, not an object; ignored" in listed
    assert "⚠ jobs.json: workdir: is a number, not text; ignored" in listed
