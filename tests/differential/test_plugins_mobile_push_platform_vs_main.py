"""The `push` platform (`deliver: push`) against `main`'s: a cron job's result reaches the phones as `main` sends it.

This tree: a paired profile (relay URL and install key in `.env`, the preview key in `plugin-data/hermes-mobile-push`)
with the connector enabled and a due job whose `deliver` is `push`; `hermes gateway run` turns the platform on by
itself (no `platforms.push` in config.yaml), runs the job against a scripted model and delivers its wrapped result.
`main` (b.sh): its catalog plugin's live sender is handed the same wrapped text with the route metadata main's
gateway gives a cron delivery (job id, notify, the run's session; main_mobile_push_delivery.py), the run's session
stored as main's gateway stored it. A stand-in relay records each `/notify`; both sides must send the same
notification once the preview is opened with the profile's key (title, the body without the cron header and footer,
the job's name as the subtitle, kind, thread, the job and the run's conversation, the install key as the bearer,
nothing readable outside the sealed part), and neither files a conversation beside the run's.
"""

import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
from hermes_plugin import testing
from test_plugins_mobile_push_vs_main import HERE, INSTALL_KEY, PLUGIN, Relay, _paired, opened
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.core.home import Home
from hermes.plugins import Plugins

PORT = Path(__file__).resolve().parents[2] / "plugins" / "hermes-mobile-app-connector"
LOADED = testing.load(PORT)
PUSH: Any = import_module(f"{LOADED.package}.push")
PUSH_PLATFORM: Any = import_module(f"{LOADED.package}.push_platform")
PROFILE: Any = import_module(f"{LOADED.package}.profile")

HERMES = str(Path(sys.executable).parent / "hermes")
JOB, NAME = "a1b2c3d4e5f6", "disk report"
ANSWER = "**Disk** is at `61%`. Nothing to do."
WRAPPED = (f"Cronjob Response: {NAME}\n(job_id: {JOB})\n-------------\n\n{ANSWER}\n\n"
           f"To stop or manage this job, send me a new message (e.g. \"stop reminder {NAME}\").")
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]


@pytest.fixture
def stand_in() -> Iterator[Relay]:
    server = Relay()
    yield server
    server.server.shutdown()
    server.server.server_close()


def _job(due: datetime) -> dict[str, Any]:
    created = due - timedelta(minutes=60)
    return {"id": JOB, "name": NAME, "prompt": "How is the disk?", "skills": [], "skill": None, "model": None,
            "provider": None, "base_url": None, "script": None, "no_agent": False, "monitor_script": None,
            "monitor_url": None, "monitor_state": None, "context_from": None,
            "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "schedule_display": "every 60m",
            "repeat": {"times": None, "completed": 0}, "enabled": True, "state": "scheduled", "paused_at": None,
            "paused_reason": None, "created_at": created.isoformat(), "next_run_at": due.isoformat(),
            "last_run_at": None, "last_status": None, "last_error": None, "last_delivery_error": None,
            "last_delivery_unverified": None, "last_failure": None, "failure_streak": 0, "deliver": "push",
            "origin": None, "enabled_toolsets": None, "workdir": None}


def _filed(home: Path, session_id: str) -> tuple[str, str, list[tuple[str, str]]]:
    with sqlite3.connect(home / "state.db") as db:
        source, title = db.execute("SELECT source, title FROM sessions WHERE id = ?", (session_id,)).fetchone()
        rows = db.execute("SELECT role, content FROM messages WHERE session_id = ? ORDER BY id",
                          (session_id,)).fetchall()
    return source, title, rows


def _main(tmp_path: Path, relay: Relay, text: str, *how: str) -> tuple[dict[str, Any], Path]:
    """main's push platform sends *text*; *how*: the gateway's route metadata (and the run's source), else the
    standalone sender."""
    home = tmp_path / "main"
    _paired(home, relay)
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"),
               HERMES_MOBILE_PUSH_RELAY_URL=relay.url, HERMES_MOBILE_PUSH_INSTALL_KEY=INSTALL_KEY)
    before = len(relay.received)
    done = subprocess.run([*prefix, str(HERE / "main_mobile_push_delivery.py"), str(PLUGIN), "device", text, *how],
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0 and json.loads(done.stdout.splitlines()[-1]).get("success"), done.stderr[-4000:]
    assert len(relay.received) == before + 1, relay.received
    return opened(relay.received[-1]), home


def _ours(tmp_path: Path, relay: Relay, steps: list[dict[str, Any]]) -> tuple[dict[str, Any], Path]:
    home = tmp_path / "ours"
    _paired(home, relay)
    (home / "cron").mkdir()
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [_job(due)], "updated_at": due.isoformat()}))
    model = fake_provider.serve(steps, tmp_path / "model.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
    before = len(relay.received)
    relay.arrived.clear()
    gateway = subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        assert relay.arrived.wait(120), "the job's result never reached the relay"
        until(lambda: _delivered(home), timeout=10, why="the run was not booked as delivered")  # booked after it
    finally:
        gateway.terminate()
        gateway.wait(timeout=60)
        model.shutdown()
        model.server_close()
    sent = relay.received[before:]
    assert len(sent) == 1, sent
    assert relay.paths[-1:] == ["/notify"] and "/activity" not in relay.paths  # a cron run is not on the Live Activity
    return opened(sent[0]), home


def _sessions(home: Path) -> list[tuple[str, str]]:
    with sqlite3.connect(home / "state.db") as db:
        return db.execute("SELECT id, source FROM sessions ORDER BY id").fetchall()


def _delivered(home: Path) -> bool:
    try:
        with sqlite3.connect(home / "cron" / "executions.db") as db:
            return db.execute("SELECT delivery_outcome FROM executions WHERE job_id = ?", (JOB,)).fetchone() == (
                "delivered",)
    except sqlite3.Error:
        return False


def test_a_cron_jobs_result_reaches_the_phones_as_mains(tmp_path: Path, stand_in: Relay) -> None:
    """The gateway runs the job and sends its answer on the live platform, naming the job and the run's conversation
    (main's `_live_route_metadata`); the app opens the run itself, so no other conversation is filed."""
    ours, our_home = _ours(tmp_path, stand_in, [{"text": ANSWER}])
    [(run, source)] = _sessions(our_home)   # the run's own conversation, nothing filed beside it
    assert source == "cron" and _filed(our_home, run)[2][-1] == ("assistant", ANSWER)
    theirs, their_home = _main(tmp_path, stand_in, WRAPPED,
                               json.dumps({"job_id": JOB, "notify": True, "session_id": run}), "cron")
    assert ours == theirs
    assert _sessions(their_home) == [(run, "cron")]   # main filed nothing either
    assert theirs["private"]["subtitle"] == NAME and theirs["private"]["body"] == "Disk is at 61%. Nothing to do."
    # The app is sent the run's conversation (main's relay post keeps job_id/notify out of the preview).
    assert theirs["private"]["hermes"] == {"session_id": run, "profile": "default", "source": "cron",
                                           "kind": "delivery"}
    assert theirs["bearer"] == f"Bearer {INSTALL_KEY}" and ANSWER not in json.dumps(theirs["public"])


def test_a_failed_runs_notice_is_filed_as_mains(tmp_path: Path, stand_in: Relay) -> None:
    """A failure notice is not the run's answer (main's `run_session_id` is None for it): it names the job only, and
    the delivery is filed as a scheduled delivery of its own, as main's live sender files it."""
    ours, our_home = _ours(tmp_path, stand_in, [{"status": 400, "error": "model refused"}] * 4)
    filed = ours["private"]["hermes"]["session_id"]
    assert (filed, "cron") in _sessions(our_home)
    _, title, [(role, notice)] = _filed(our_home, filed)
    assert role == "assistant" and "model refused" in notice
    wrapped = (f"Cronjob Response: {NAME}\n(job_id: {JOB})\n-------------\n\n{notice}\n\n"
               f"To stop or manage this job, send me a new message (e.g. \"stop reminder {NAME}\").")
    theirs, their_home = _main(tmp_path, stand_in, wrapped, json.dumps({"job_id": JOB, "notify": True}))
    their_filed = theirs["private"]["hermes"]["session_id"]
    assert _filed(their_home, their_filed) == ("cron", title, [("assistant", notice)])

    def unfiled(note: dict[str, Any]) -> dict[str, Any]:   # each store mints its own id
        return json.loads(json.dumps(note).replace(filed, "<filed>").replace(their_filed, "<filed>"))

    assert unfiled(ours) == unfiled(theirs)


def test_a_delivery_that_names_no_run_is_filed_as_mains(tmp_path: Path, stand_in: Relay) -> None:
    """A delivery without an origin (main: the standalone sender, cron outside the gateway) files its text as a
    conversation of its own: the port's payload on a real plugin handle against main's `_standalone_send`."""
    theirs, their_home = _main(tmp_path, stand_in, WRAPPED)
    home = tmp_path / "ours"
    _paired(home, stand_in)
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\n")
    with closing(Plugins.open(Home.at(home), {"TZ": "UTC"})) as plugins:
        handle = plugins.activation("hermes-mobile-app-connector").handle
        notification = PUSH_PLATFORM.payload(PROFILE.Profile(handle), WRAPPED, "device")
        PUSH.post(stand_in.url, INSTALL_KEY, home, notification)
    ours = opened(stand_in.received[-1])
    filed, their_filed = ours["private"]["hermes"]["session_id"], theirs["private"]["hermes"]["session_id"]
    assert _filed(home, filed) == _filed(their_home, their_filed) == ("push", "Push delivery", [
        ("assistant", ANSWER)])

    def unfiled(note: dict[str, Any]) -> dict[str, Any]:   # each store mints its own id
        return json.loads(json.dumps(note).replace(filed, "<filed>").replace(their_filed, "<filed>"))

    assert unfiled(ours) == unfiled(theirs)
