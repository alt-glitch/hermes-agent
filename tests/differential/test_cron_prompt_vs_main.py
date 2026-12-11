"""The message a cron run sends the model is `main`'s, byte for byte, for every part a job can add.

Each case is a home (skills, scripts, earlier run documents, config) and a job record as `main`
stores it. `main` assembles the message with its own `_build_job_prompt` in its environment, over a
copy of the home; the rewrite with `hermes.cron.host.Work.message` over another copy. The only text
masked is the run-time line, which reads each side's clock.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv

from hermes.core.clock import Instant
from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.cron.host import Config as CronConfig
from hermes.cron.host import Work
from hermes.cron.record import Job, decode
from hermes.cron.run import Result

pytestmark = [pytest.mark.platforms("linux"), requires_main]

MAIN_DRIVER = """
import json, sys
from cron.jobs import _apply_skill_fields
from cron.scheduler_prompt import _build_job_prompt
job = _apply_skill_fields(json.load(sys.stdin))   # as the due scan hands a job to the run
print(json.dumps({"prompt": _build_job_prompt(job)}))
"""
TIME = re.compile(r"\[CURRENT RUN TIME: [^\]]*\]")


def _skill(home: Path, where: str, name: str, body: str, front: str = "") -> None:
    folder = home / "skills" / where / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {name} skill\n{front}---\n\n{body}\n")


def _home(root: Path, config: str = "") -> Path:
    home = root / "home"
    (home / "cron").mkdir(parents=True)
    _skill(home, "notes", "daily-digest", "# Digest\n\nCollect the day's notes and summarise them.")
    _skill(home, "ops", "disk-watch", "Check `df -h` and report volumes over 90%.\nSkill dir: ${HERMES_SKILL_DIR}")
    _skill(home, "a", "twin", "first twin")
    _skill(home, "b", "twin", "second twin")
    _skill(home, "ops", "switched-off", "never loaded")
    (home / "config.yaml").write_text("skills:\n  disabled: [switched-off]\n" + config)
    return home


def _job(**fields: Any) -> dict[str, Any]:
    base = {"id": "a1b2c3d4e5f6", "name": "digest", "prompt": "Summarise today.", "skills": [], "skill": None,
            "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "deliver": "local",
            "enabled": True, "state": "scheduled", "created_at": "2026-12-11T08:00:00+00:00"}
    return base | fields


def _main(home: Path, job: dict[str, Any]) -> str:
    run = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", MAIN_DRIVER], input=json.dumps(job),
                         capture_output=True, text=True, timeout=120,
                         env={"BENCH_HOME": str(home), "TZ": "UTC", "PATH": "/usr/bin:/bin"})
    assert run.returncode == 0, run.stderr[-3000:]
    return json.loads(run.stdout.strip().splitlines()[-1])["prompt"]


def _ours(home: Path, job: dict[str, Any]) -> str:
    decoded = decode(0, job, CronConfig.of({}, {}).zone)
    assert isinstance(decoded, Job), decoded
    from hermes.core.config.store import ConfigStore

    tree = ConfigStore(home).load(lookup=lambda _: None).to_dict()
    work = Work(Home.at(home), {"HOME": str(home)}, CronConfig.of(tree, {}), None,
                lambda *_: Result(True, ""), Config(tree))
    return work.message(decoded, Instant.now(), manual=False)


CASES = {
    "one skill": _job(skills=["daily-digest"], skill="daily-digest"),
    "two skills, one missing": _job(skills=["daily-digest", "no-such-skill", "disk-watch"]),
    "legacy single skill": _job(skills=None, skill="disk-watch"),
    "ambiguous name": _job(skills=["twin"]),
    "disabled skill": _job(skills=["switched-off", "daily-digest"]),
    "category path": _job(skills=["notes/daily-digest"]),
    "duplicate listed twice": _job(skills=["daily-digest", "daily-digest"]),
    "no skills": _job(),
    "run-now context": _job(manual_run_prompt=None),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_message_is_mains(case: str, tmp_path: Path) -> None:
    job = CASES[case]
    theirs_home = _home(tmp_path / "main")
    ours_home = tmp_path / "ours" / "home"
    shutil.copytree(theirs_home, ours_home)
    theirs = _main(theirs_home, job).replace(str(theirs_home), "<HOME>")
    ours = _ours(ours_home, job).replace(str(ours_home), "<HOME>")
    assert TIME.sub("<T>", ours) == TIME.sub("<T>", theirs)
