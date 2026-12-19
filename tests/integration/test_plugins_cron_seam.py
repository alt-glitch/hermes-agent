"""`plugin.cron` (API 1.6) through the real host: a plugin schedules a job of its own by name, as `main`'s
cron.plugin_api.ensure_named_job did for the mobile connector's follow-up reply.

`main`'s rules (cron/plugin_api.py): the job named exactly that is returned as stored (disabled ones count, nothing
is updated); two or more with that name are refused and nothing is created; a name with leading or trailing spaces
is refused before anything is written; otherwise the job is created as `hermes cron add` creates it. The job a plugin
creates is the one the cron CLI lists and runs.
"""

import json
from contextlib import closing
from pathlib import Path

import pytest
from hermes_plugin import PluginError

from hermes.core.home import Home
from hermes.plugins import Plugins

MANIFEST = """\
[plugin]
id = "scheduler"
name = "Scheduler"
version = "1.0.0"
api = "1.6"
"""


def _home(tmp_path: Path, config: str = "") -> Path:
    folder = tmp_path / "plugins" / "scheduler"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST)
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: [scheduler]\n" + config)
    return tmp_path


def _jobs(home: Path) -> list[dict]:
    path = home / "cron" / "jobs.json"
    return json.loads(path.read_text())["jobs"] if path.exists() else []


def test_a_job_is_created_once_by_its_name(tmp_path: Path) -> None:
    home = _home(tmp_path)
    with closing(Plugins.open(Home.at(home), {"TZ": "UTC"})) as plugins:
        cron = plugins.activation("scheduler").handle.cron
        first = cron.ensure("follow-up-1", prompt="Report back.", schedule="in 1m", repeat=1, deliver="local",
                            toolsets=["web"])
        again = cron.ensure("follow-up-1", prompt="Something else.", schedule="every 2h")
        assert cron.scheduling_allowed() is False
    assert first == again
    [job] = _jobs(home)
    assert (job["id"], job["name"], job["prompt"], job["deliver"], job["enabled_toolsets"]) == (
        first, "follow-up-1", "Report back.", "local", ["web"])
    assert job["schedule"]["kind"] == "once" and job["repeat"] == {"times": 1, "completed": 0}
    assert job["enabled"] is True and job["next_run_at"]


def test_what_is_refused_creates_nothing(tmp_path: Path) -> None:
    home = _home(tmp_path, "cron:\n  allow_agent_scheduling: true\n")
    with closing(Plugins.open(Home.at(home), {"TZ": "UTC"})) as plugins:
        cron = plugins.activation("scheduler").handle.cron
        assert cron.scheduling_allowed() is True
        for name in ("", " padded", "padded "):
            with pytest.raises(PluginError, match="must not be empty or start or end with a space"):
                cron.ensure(name, prompt="x", schedule="in 1m")
        with pytest.raises(PluginError, match=r"could not be scheduled: .*schedule"):
            cron.ensure("bad-schedule", prompt="x", schedule="whenever")
        assert _jobs(home) == []
        cron.ensure("twice", prompt="one", schedule="in 1m")
    jobs = _jobs(home)
    jobs.append({**jobs[0], "id": "another00000"})
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    with (closing(Plugins.open(Home.at(home), {"TZ": "UTC"})) as plugins,
          pytest.raises(PluginError, match=r"2 scheduled jobs are named 'twice'; nothing was created")):
        plugins.activation("scheduler").handle.cron.ensure("twice", prompt="one", schedule="in 1m")
    assert len(_jobs(home)) == 2
