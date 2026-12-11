"""A job's script runs as `main` runs it: what the model is sent, what the run document says and
what the chat gets, for the pre-run collector and for `no_agent` jobs, on success, empty output,
the wake gate, a non-zero exit, a timeout, a missing file and a path outside `scripts/`.

`main`'s side runs its own `_prepare_job_prompt` / `_run_no_agent_job` and `_compose_run_delivery`
in its environment over a copy of the home (shell scripts: `main`'s managed-Python bootstrap does
not exist on this host, survey `_refs/tmp/cron/r2/survey-features.md` §2). The rewrite's side runs
`hermes.cron.host.Work.run` with a turn that records the message. The run-time line and the run
time stamp read each side's clock and are masked; the homes' paths are masked.
"""
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv

from hermes.core.clock import Instant
from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.cron.host import Config as CronConfig
from hermes.cron.host import Work
from hermes.cron.ledger import Owner, Status
from hermes.cron.record import Job, decode
from hermes.cron.run import Result, deliver
from hermes.store.cron import Execution

pytestmark = [pytest.mark.platforms("linux"), requires_main]

MAIN_DRIVER = """
import json, sys
from cron import scheduler as s
from cron.jobs import _apply_skill_fields
job = _apply_skill_fields(json.load(sys.stdin))
early, prompt = s._prepare_job_prompt(job, job["id"], job["name"], None, None)
if early is None:
    out = {"prompt": prompt}
else:
    ok, doc, response, error = early
    content = s._compose_run_delivery(job, success=ok, error=error, final_response=response, output_file=None)[0]
    out = {"ok": ok, "doc": doc, "delivered": content if not (ok and s._is_cron_silence_response(content)) else ""}
print(json.dumps(out))
"""
MASKS = [(re.compile(r"\[CURRENT RUN TIME: [^\]]*\]"), "<T>"), (re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"), "<TS>")]
SCRIPTS = {
    "data.sh": "echo 'disk: 91% on /var'\necho 'load: 2.0'\n",
    "empty.sh": "true\n",
    "gate.sh": "echo 'nothing new'\necho '{\"wakeAgent\": false}'\n",
    "fail.sh": "echo partial\necho 'token=sk-abc123def456ghi789jkl012mno345' >&2\nexit 3\n",
    "slow.sh": "sleep 5\necho late\n",
    "silent.sh": "echo '[SILENT]'\n",
}


def _home(root: Path) -> Path:
    home = root / "home"
    (home / "cron").mkdir(parents=True)
    (home / "scripts").mkdir()
    for name, body in SCRIPTS.items():
        (home / "scripts" / name).write_text(f"#!/bin/bash\n{body}")
    (root / "outside.sh").write_text("echo outside\n")
    (home / "config.yaml").write_text("cron:\n  script_timeout_seconds: 1\n")
    return home


def _job(**fields: Any) -> dict[str, Any]:
    base = {"id": "a1b2c3d4e5f6", "name": "watch", "prompt": "Report on the data.", "skills": [], "skill": None,
            "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "deliver": "local",
            "enabled": True, "state": "scheduled", "created_at": "2026-12-11T08:00:00+00:00", "wrap_response": False}
    return base | fields


def _mask(text: str, home: Path) -> str:
    text = text.replace(str(home.resolve()), "<HOME>").replace(str(home), "<HOME>")
    for pattern, replacement in MASKS:
        text = pattern.sub(replacement, text)
    return text


def _main(home: Path, job: dict[str, Any]) -> dict[str, Any]:
    run = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", MAIN_DRIVER], input=json.dumps(job),
                         capture_output=True, text=True, timeout=120,
                         env={"BENCH_HOME": str(home), "TZ": "UTC", "PATH": "/usr/bin:/bin", "HOME": str(home.parent),
                              "HERMES_CRON_SCRIPT_TIMEOUT": "1"})
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    return {k: _mask(v, home) if isinstance(v, str) else v for k, v in got.items()}


class Courier:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def homes(self):
        from hermes.cron.deliver import Target
        return {"telegram": Target("telegram", "1")}

    def send(self, target, text):
        from hermes.cron.deliver import Sent
        self.sent.append(text)
        return Sent(True)


def _ours(home: Path, job: dict[str, Any]) -> dict[str, Any]:
    decoded = decode(0, job | {"deliver": "telegram"}, CronConfig.of({}, {}).zone)
    assert isinstance(decoded, Job), decoded
    sent: list[str] = []

    def turn(_job: Job, message: str, _env: object, _lost: object) -> Result:
        sent.append(message)
        return Result(True, "ok")

    environ = {"HOME": str(home.parent), "PATH": "/usr/bin:/bin", "HERMES_CRON_SCRIPT_TIMEOUT": "1"}
    work = Work(Home.at(home), environ, CronConfig.of({"cron": {"script_timeout_seconds": 1}}, environ), Courier(),
                turn, Config({}))
    now = Instant.now()
    row = Execution("e1", decoded.id, "tick", Owner("me", 1, 1), Status.RUNNING, now, now, None, None, None, now, None)
    outcome = work.run(decoded, row, threading.Event())
    if sent:
        return {"prompt": _mask(sent[0], home)}
    docs = sorted((home / "cron" / "output" / decoded.id).glob("*.md"))
    courier = Courier()
    deliver(decoded, Result(outcome.status is Status.COMPLETED, outcome.text, outcome.error, outcome.notice), courier,
            False)
    return {"ok": outcome.status is Status.COMPLETED, "doc": _mask(docs[-1].read_text(), home),
            "delivered": _mask(courier.sent[0], home) if courier.sent else ""}


CASES = {
    "pre-run data": _job(script="data.sh"),
    "pre-run empty output": _job(script="empty.sh"),
    "pre-run wake gate": _job(script="gate.sh"),
    "pre-run exit 3": _job(script="fail.sh"),
    "pre-run timeout": _job(script="slow.sh"),
    "pre-run missing": _job(script="missing.sh"),
    "pre-run outside scripts/": _job(script="../outside.sh"),
    "no_agent data": _job(script="data.sh", no_agent=True),
    "no_agent empty": _job(script="empty.sh", no_agent=True),
    "no_agent wake gate": _job(script="gate.sh", no_agent=True),
    "no_agent exit 3": _job(script="fail.sh", no_agent=True),
    "no_agent timeout": _job(script="slow.sh", no_agent=True),
    "no_agent missing": _job(script="missing.sh", no_agent=True),
    "no_agent silent": _job(script="silent.sh", no_agent=True),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_script_runs_as_in_main(case: str, tmp_path: Path) -> None:
    job = CASES[case]
    theirs_home = _home(tmp_path / "main")
    ours_home = _home(tmp_path / "ours")
    theirs = _main(theirs_home, job)
    ours = _ours(ours_home, job)
    assert ours == theirs
    shutil.rmtree(tmp_path / "main", ignore_errors=True)
