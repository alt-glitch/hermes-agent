"""`/cron` on the server's host over a generated home's real job store: what the terminal differential cannot drive
with one line for both sides (an edit takes the exact job id), and a job whose next run has passed unfired."""

import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config import yaml
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE, ServerHost
from hermes.slash import Surface, dispatch

STRINGS = Strings.for_profile(Path("/nonexistent"), {}, {})


@pytest.fixture
def cron(tmp_path: Path) -> Any:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      "  base_url: http://127.0.0.1:9/v1\n")
    app = assembly.start(Home.at(home))
    config: Any = yaml.parse((home / "config.yaml").read_text())
    environ = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    host = ServerHost(app.services, None, environ, config, STRINGS, Surface.CLI, home)
    yield (lambda line: dispatch(line, host, TABLE).plain()), home
    app.close()


def test_edit_replaces_merges_and_clears_a_jobs_skills(cron: Any) -> None:
    say, _home = cron
    created = say('/cron add "every 2h" "Check the logs" --skill alpha --skill beta --skill alpha')
    job = re.search(r"Created job: ([0-9a-f]+)", created)
    assert job is not None and "Skills: alpha, beta" in created
    ref = job.group(1)
    assert "Skills: alpha, gamma" in say(f"/cron edit {ref} --remove-skill beta --add-skill gamma --add-skill alpha")
    assert "Skills: delta" in say(f"/cron edit {ref} --skill delta --add-skill ignored")
    cleared = say(f"/cron edit {ref} --clear-skills --skill ignored --schedule 'every 4h'")
    assert cleared.splitlines() == [f"(^_^)b Updated job: {ref}", "  Schedule: every 240m", "  Skills: none"]


def test_a_job_whose_next_run_passed_unfired_reads_as_overdue(cron: Any) -> None:
    say, home = cron
    ref = re.search(r"Created job: ([0-9a-f]+)", say('/cron add "every 2h" "Check the logs"'))
    assert ref is not None
    path = home / "cron" / "jobs.json"
    stored = json.loads(path.read_text())
    stored["jobs"][0]["next_run_at"] = "2026-01-01T00:00:00+00:00"
    path.write_text(json.dumps(stored))
    listed = say("/cron list")
    assert "  Overdue: 2026-01-01T00:00:00+00:00  (" in listed and "is the scheduler running?)" in listed
    assert "      Overdue: 2026-01-01T00:00:00+00:00" in say("/cron")
    say(f"/cron pause {ref.group(1)}")
    refused = say(f"/cron run {ref.group(1)}")   # main 63f09c2d2c: a refused run-now never reads as triggered
    assert refused.startswith(f"(x_x) Did not run job: ") and "Triggered" not in refused
    assert "  Next run: 2026-01-01T00:00:00+00:00" in say("/cron list --all")
