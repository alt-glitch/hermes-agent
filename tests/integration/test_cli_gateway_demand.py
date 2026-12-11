"""The chat surfaces start the installed gateway only when a cron job needs it, and never fail for it.

`hermes.cli.gateway_demand.ensure` runs at REPL start, before `chat -q` and before `-z`. A home with no
runnable job never asks the gateway package anything; one with a job asks `start_if_installed` once; a
start that raises leaves the chat alone.
"""

import json
from pathlib import Path

import pytest

from hermes.cli import gateway_demand
from hermes.core.home import Home

JOB = {"id": "a1", "name": "n", "schedule": {"kind": "interval", "minutes": 60}, "enabled": True}


def home_with(tmp_path: Path, jobs: object | None) -> Home:
    home = Home.at(str(tmp_path / "home"))
    if jobs is not None:
        (tmp_path / "home" / "cron").mkdir(parents=True)
        text = jobs if isinstance(jobs, str) else json.dumps(jobs)
        (tmp_path / "home" / "cron" / "jobs.json").write_text(text)
    return home


@pytest.mark.parametrize("jobs, wanted", [
    (None, False),
    ({"jobs": []}, False),
    ({"jobs": [JOB]}, True),
    ([JOB], True),
    ({"jobs": {"a1": JOB}}, True),
    ({"jobs": [{**JOB, "enabled": False}]}, False),
    ({"jobs": [{**JOB, "state": "paused"}]}, False),
    ({"jobs": [{**JOB, "enabled": False}, JOB]}, True),
    ("{not json", False),
    ({"jobs": "x"}, False),
])
def test_a_runnable_job_is_what_wants_a_gateway(jobs: object, wanted: bool, tmp_path: Path) -> None:
    home = home_with(tmp_path, jobs)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    assert gateway_demand.wanted(home) is wanted
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before   # read only


@pytest.mark.parametrize("jobs, calls", [(None, 0), ({"jobs": [JOB]}, 1), ({"jobs": [{**JOB, "enabled": False}]}, 0)])
def test_ensure_asks_the_gateway_only_when_wanted(jobs: object, calls: int, tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    import hermes.gateway

    asked: list[Home] = []
    monkeypatch.setattr(hermes.gateway, "start_if_installed", lambda home, environ: asked.append(home) or
                        hermes.gateway.GatewayStart(hermes.gateway.StartOutcome.RUNNING))
    gateway_demand.ensure(home_with(tmp_path, jobs), {})
    assert len(asked) == calls


def test_a_failing_start_never_reaches_the_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    import hermes.gateway

    def boom(home: Home, environ: object) -> None:
        raise RuntimeError("systemctl went away")

    monkeypatch.setattr(hermes.gateway, "start_if_installed", boom)
    gateway_demand.ensure_behind(home_with(tmp_path, {"jobs": [JOB]}), {}).join(5)
    assert capsys.readouterr() == ("", "")
