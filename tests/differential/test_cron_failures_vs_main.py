"""When jobs fail, the rewrite tells the user what `main` tells them and keeps `main`'s incidents.

`main` prepares a home with its own API (a job failing three times with a provider error, its incident
told; a script job whose incident the user acknowledged; a healthy job), then:

- `hermes cron incidents` (all, by state, `ack` without an id, `ack` of an unknown id) and
  `hermes cron doctor` print the same text with the same exit codes from both builds;
- the rewrite files the same failure under `main`'s incident id (so the throttle and an
  acknowledgement carry across an upgrade), and composes `main`'s notice for it, nudge included.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import hermes, launcher, requires_main, venv

from hermes.cron import failure
from hermes.cron.failure import Cause, Failure
from hermes.cron.record import Job, decode

pytestmark = [pytest.mark.platforms("linux"), requires_main]

SETUP = """
import json
from cron import jobs, scheduler as s
from cron.incidents import ack_incident
a = jobs.create_job(prompt="Check the build.", schedule="0 * * * *", name="build-check")
b = jobs.create_job(prompt="Daily digest.", schedule="0 7 * * *", name="digest")
c = jobs.create_job(prompt="Say hi.", schedule="every 2h", name="healthy")
err_a = "RuntimeError: Error code: 500 - upstream server error"
for i in range(3):
    withheld, inc_a = s._upsert_incident_for_failure(jobs.get_job(a["id"]), err_a)
    if not withheld:
        s._mark_incident_alerted(inc_a)
    jobs.mark_job_run(a["id"], False, err_a)
err_b = "Script exited with code 2: boom"
withheld, inc_b = s._upsert_incident_for_failure(jobs.get_job(b["id"]), err_b)
s._mark_incident_alerted(inc_b)
jobs.mark_job_run(b["id"], False, err_b)
ack_incident(inc_b)
jobs.mark_job_run(c["id"], True)
job_a = jobs.get_job(a["id"])
notice = s._summarize_cron_failure_for_delivery(job_a, err_a) + s._failure_streak_nudge(job_a)
print(json.dumps({"a": a["id"], "inc_a": inc_a, "err_a": err_a, "notice": notice}))
"""
COMMANDS = [["cron", "incidents"], ["cron", "incidents", "--state", "closed"],
            ["cron", "incidents", "--state", "resolved"], ["cron", "incidents", "ack"],
            ["cron", "incidents", "ack", "nope_1"], ["cron", "doctor"]]


@pytest.fixture(scope="module")
def prepared(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    home = tmp_path_factory.mktemp("failures") / "home"
    home.mkdir()
    run = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", SETUP], capture_output=True, text=True,
                         timeout=180, env={"BENCH_HOME": str(home), "TZ": "UTC", "PATH": "/usr/bin:/bin",
                                           "HOME": str(home.parent)})
    assert run.returncode == 0, run.stderr[-3000:]
    return home, json.loads(run.stdout.strip().splitlines()[-1])


def _run(binary: str, home: Path, argv: list[str]) -> tuple[int, str]:
    env = {"HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1", "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": str(home.parent)}
    if binary == "main":
        cmd = [str(launcher()), str(hermes()), *argv]
        env["BENCH_HOME"] = str(home)
    else:
        cmd = [str(Path(sys.executable).parent / "hermes"), *argv]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
    # INTENDED: `main` made this file for its incidents alone; the store adds `main`'s executions table
    # through its upgrade engine, which keeps a copy and says so once on stderr.
    told = "".join(line for line in done.stderr.splitlines(keepends=True)
                   if not line.startswith("Upgraded executions.db"))
    return done.returncode, done.stdout + told


@pytest.mark.parametrize("argv", COMMANDS, ids=[" ".join(c) for c in COMMANDS])
def test_the_commands_answer_as_mains(argv: list[str], prepared: tuple[Path, dict], tmp_path: Path) -> None:
    home, _ = prepared
    theirs, ours = tmp_path / "main" / "home", tmp_path / "ours" / "home"
    shutil.copytree(home, theirs)
    shutil.copytree(home, ours)
    assert _run("ours", ours, argv) == _run("main", theirs, argv)


def test_the_same_failure_is_the_same_incident_and_the_same_notice(prepared: tuple[Path, dict]) -> None:
    home, made = prepared
    raw = next(j for j in json.loads((home / "cron" / "jobs.json").read_text())["jobs"] if j["id"] == made["a"])
    job = decode(0, raw, __import__("datetime").UTC)
    assert isinstance(job, Job)
    key = failure.incident_key(job.id, failure.signature(job.id, made["err_a"]))
    assert key == made["inc_a"]
    told = failure.notice(job, Failure(Cause.PROVIDER, made["err_a"], "server_error"), "~/unused/",
                          backup_phrase="No backup provider is configured — add one with `hermes fallback add`, or "
                          "set a cron-wide default via `cron.model` + `cron.model_provider` in config.yaml.")
    assert told + failure.nudge(job, failure.DEFAULT_NUDGE) == made["notice"]
