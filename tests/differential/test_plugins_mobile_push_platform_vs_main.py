"""The `push` platform (`deliver: push`) against `main`'s: a cron job's result reaches the phones as `main` sends it.

This tree: a paired profile (relay URL and install key in `.env`, the preview key in `plugin-data/hermes-mobile-push`)
with the connector enabled and a due job whose `deliver` is `push`; `hermes gateway run` turns the platform on by
itself (no `platforms.push` in config.yaml), runs the job against a scripted model and delivers its wrapped result.
`main` (b.sh): its catalog plugin's push sender is handed the same wrapped text (main_mobile_push_delivery.py). A
stand-in relay records each `/notify`; both sides must send the same notification once the preview is opened with
the profile's key (title, the body without the cron header and footer, the job's name as the subtitle, kind, thread,
the install key as the bearer, nothing readable outside the sealed part), and each must file the same conversation
in its own state.db (source, title, the delivered text as one assistant row).
"""

import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_plugins_mobile_push_vs_main import HERE, INSTALL_KEY, PLUGIN, Relay, _paired, opened
from tests.e2e import fake_provider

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


def _comparable(note: dict[str, Any]) -> dict[str, Any]:
    """The filed conversation's id is minted by each side's store (`main`'s `push_delivery_<hex>`, nothing reads the
    prefix); the conversation itself is compared through `_filed`."""
    public = {**note["public"], "hermes": {**note["public"]["hermes"], "session_id": "<filed>"}}
    private = {**note["private"], "hermes": {**note["private"]["hermes"], "session_id": "<filed>"}}
    return {**note, "public": public, "private": private}


def _main(tmp_path: Path, relay: Relay) -> tuple[dict[str, Any], tuple[str, str, list[tuple[str, str]]]]:
    home = tmp_path / "main"
    _paired(home, relay)
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"),
               HERMES_MOBILE_PUSH_RELAY_URL=relay.url, HERMES_MOBILE_PUSH_INSTALL_KEY=INSTALL_KEY)
    done = subprocess.run([*prefix, str(HERE / "main_mobile_push_delivery.py"), str(PLUGIN), "device", WRAPPED],
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0 and json.loads(done.stdout.splitlines()[-1]).get("success"), done.stderr[-4000:]
    assert len(relay.received) == 1, relay.received
    note = opened(relay.received[0])
    return note, _filed(home, note["private"]["hermes"]["session_id"])


def _ours(tmp_path: Path, relay: Relay) -> tuple[dict[str, Any], tuple[str, str, list[tuple[str, str]]]]:
    home = tmp_path / "ours"
    _paired(home, relay)
    (home / "cron").mkdir()
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [_job(due)], "updated_at": due.isoformat()}))
    model = fake_provider.serve([{"text": ANSWER}], tmp_path / "model.jsonl")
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
        deadline = time.monotonic() + 10   # the run is booked after its delivery
        while time.monotonic() < deadline and not _delivered(home):
            time.sleep(0.1)
        assert _delivered(home), "the run was not booked as delivered"
    finally:
        gateway.terminate()
        gateway.wait(timeout=60)
        model.shutdown()
        model.server_close()
    sent = relay.received[before:]
    assert len(sent) == 1, sent
    note = opened(sent[0])
    return note, _filed(home, note["private"]["hermes"]["session_id"])


def _delivered(home: Path) -> bool:
    try:
        with sqlite3.connect(home / "cron" / "executions.db") as db:
            return db.execute("SELECT delivery_outcome FROM executions WHERE job_id = ?", (JOB,)).fetchone() == (
                "delivered",)
    except sqlite3.Error:
        return False


def test_a_cron_jobs_result_reaches_the_phones_as_mains(tmp_path: Path, stand_in: Relay) -> None:
    theirs, their_filed = _main(tmp_path, stand_in)
    stand_in.received.clear()
    ours, our_filed = _ours(tmp_path, stand_in)
    assert _comparable(ours) == _comparable(theirs)
    assert our_filed == their_filed
    assert theirs["private"]["subtitle"] == NAME and theirs["private"]["body"] == "Disk is at 61%. Nothing to do."
    assert theirs["bearer"] == f"Bearer {INSTALL_KEY}" and ANSWER not in json.dumps(theirs["public"])
