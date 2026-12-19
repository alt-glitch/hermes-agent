"""A scheduled job, end to end: `hermes gateway run` hosts the profile's scheduler, the job's turn
runs through the agent against `tests/e2e/fake_provider.py`, and the answer arrives in the loopback
platform's home channel, once.

What a user observes: a job written by `main` (its `jobs.json` record as `main` stores it) that is
due fires once; its answer is delivered to the home channel with `main`'s wrapper; the run is booked
in `cron/executions.db` (completed, delivered) and its document is under `cron/output/<id>/`; a
restarted gateway does not run or deliver it again; a paused job never fires.
"""

import importlib.util
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_cron", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")


def _record(job_id: str, name: str, due: datetime, **extra: Any) -> dict[str, Any]:
    """A record in the shape `main`'s `create_job` writes (`_refs/tmp/cron/survey-formats.md` §1.4)."""
    created = due - timedelta(minutes=60)
    return {"id": job_id, "name": name, "prompt": "Summarize my inbox", "skills": [], "skill": None, "model": None,
            "provider": None, "base_url": None, "script": None, "no_agent": False, "monitor_script": None,
            "monitor_url": None, "monitor_state": None, "context_from": None,
            "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "schedule_display": "every 60m",
            "repeat": {"times": None, "completed": 0}, "enabled": True, "state": "scheduled", "paused_at": None,
            "paused_reason": None, "created_at": created.isoformat(), "next_run_at": due.isoformat(),
            "last_run_at": None, "last_status": None, "last_error": None, "last_delivery_error": None,
            "last_delivery_unverified": None, "last_failure": None, "failure_streak": 0, "deliver": "loopback",
            "origin": None, "enabled_toolsets": None, "workdir": None, **extra}


class Platform:
    def __init__(self, port: int) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.buffer = b""
        self.frames: list[dict[str, Any]] = []

    def read_for(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                data = self.sock.recv(65536)
            except TimeoutError:
                return
            if not data:
                return
            self.buffer += data
            *lines, self.buffer = self.buffer.split(b"\n")
            self.frames += [json.loads(line) for line in lines if line]

    def sends(self) -> list[dict[str, Any]]:
        return [f for f in self.frames if f.get("op") == "send"]

    def until_sent(self, timeout: float) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout
        while not self.sends() and time.monotonic() < deadline:
            self.read_for(0.5)
        return self.sends()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[dict[str, Any]]:
    yield from _world(tmp_path, "Three new emails, none urgent.")


@pytest.fixture
def picture_world(tmp_path: Path) -> Iterator[dict[str, Any]]:
    """The job's answer attaches a chart it made (`MEDIA:` on a line of its own, as the tools write it)."""
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    for world in _world(tmp_path, f"Here is this week's chart.\nMEDIA:{chart}"):
        yield world | {"chart": chart}


def _world(tmp_path: Path, answer: str) -> Iterator[dict[str, Any]]:
    home, log = tmp_path / "home", tmp_path / "requests.jsonl"
    (home / "cron").mkdir(parents=True)
    server = fake_provider.serve([{"text": answer}], log)
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
        "loopback:\n  port: 0\n  home_channel: home\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake\nLOOPBACK_ALLOW_ALL_USERS=true\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
    procs: list[subprocess.Popen[bytes]] = []

    def launch() -> Platform:
        record = home / "gateway" / "loopback.json"
        record.unlink(missing_ok=True)
        procs.append(subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
        deadline = time.monotonic() + 30
        while not record.exists():
            assert time.monotonic() < deadline and procs[-1].poll() is None, "the gateway did not start"
            time.sleep(0.02)
        return Platform(json.loads(record.read_text())["port"])

    def stop() -> None:
        procs[-1].terminate()
        procs[-1].wait(timeout=30)

    yield {"home": home, "log": log, "launch": launch, "stop": stop, "env": env}
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
    server.shutdown()
    server.server_close()


def _model_calls(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def _rows(home: Path) -> list[tuple[Any, ...]]:
    with sqlite3.connect(home / "cron" / "executions.db") as db:
        return db.execute(
            "SELECT job_id, status, delivery_outcome, scheduled_instant, source FROM executions").fetchall()


def test_a_due_job_runs_once_and_lands_in_the_home_channel(world: dict[str, Any]) -> None:
    home: Path = world["home"]
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    paused = _record("b2c3d4e5f6a1", "paused one", due, enabled=False, state="paused", paused_at=due.isoformat())
    jobs = {"jobs": [_record("a1b2c3d4e5f6", "inbox", due), paused], "updated_at": due.isoformat()}
    (home / "cron" / "jobs.json").write_text(json.dumps(jobs, indent=2))

    chat = world["launch"]()
    sends = chat.until_sent(60)
    assert len(sends) == 1, sends
    assert sends[0]["chat"] == "home"
    assert sends[0]["text"] == ("Cronjob Response: inbox\n(job_id: a1b2c3d4e5f6)\n-------------\n\n"
                                "Three new emails, none urgent.\n\n"
                                "To stop or manage this job, send me a new message (e.g. \"stop reminder inbox\").")
    calls = _model_calls(world["log"])
    assert len(calls) == 1
    user = calls[0]["messages"][-1]["content"]
    user = user if isinstance(user, str) else "".join(p.get("text", "") for p in user)
    assert user.startswith('<hermes-notice kind="cron-run" intent="act">\nYou are running as a scheduled cron job.')
    assert user.endswith("Summarize my inbox")

    deadline = time.monotonic() + 10
    def settled() -> bool:   # the execution row and the job's record are written one after the other
        stored = json.loads((home / "cron" / "jobs.json").read_text())["jobs"]
        return (any(r[2] == "delivered" for r in _rows(home))
                and any(j["id"] == "a1b2c3d4e5f6" and j.get("last_status") for j in stored))

    while time.monotonic() < deadline and not settled():
        time.sleep(0.1)
    rows = _rows(home)
    assert [(r[0], r[1], r[2], r[4]) for r in rows] == [("a1b2c3d4e5f6", "completed", "delivered", "builtin")]
    assert rows[0][3] == due.astimezone(UTC).isoformat()
    assert len(list((home / "cron" / "output" / "a1b2c3d4e5f6").glob("*.md"))) == 1
    stored = {j["id"]: j for j in json.loads((home / "cron" / "jobs.json").read_text())["jobs"]}
    assert stored["a1b2c3d4e5f6"]["last_status"] == "ok"
    assert stored["a1b2c3d4e5f6"]["next_run_at"] == (due + timedelta(minutes=60)).isoformat()
    assert stored["b2c3d4e5f6a1"]["paused_at"] == due.isoformat()   # untouched

    status = subprocess.run([HERMES, "cron", "status"], env=world["env"], cwd=home, capture_output=True, text=True)
    assert "✓ Gateway is running — cron jobs will fire automatically" in status.stdout, status.stdout
    listed = subprocess.run([HERMES, "cron", "list"], env=world["env"], cwd=home, capture_output=True, text=True)
    assert "Scheduler is not ready" not in listed.stdout and "Last run:  " in listed.stdout, listed.stdout

    world["stop"]()
    again = world["launch"]()
    again.read_for(4)
    assert again.sends() == []
    assert len(_model_calls(world["log"])) == 1
    assert len(_rows(home)) == 1


def test_a_picture_a_job_attaches_arrives_as_a_picture_after_its_text(picture_world: dict[str, Any]) -> None:
    """`main`'s cron sends a result's `MEDIA:` files as native attachments after the text, the directive taken
    out of the text (`cron/scheduler_delivery.py` `extract_media`, `scheduler_delivery_media.py`)."""
    home: Path = picture_world["home"]
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    jobs = {"jobs": [_record("c3d4e5f6a1b2", "chart", due)], "updated_at": due.isoformat()}
    (home / "cron" / "jobs.json").write_text(json.dumps(jobs, indent=2))

    chat = picture_world["launch"]()
    chat.until_sent(60)
    chat.read_for(2)
    sends = chat.sends()
    assert [s.get("file") for s in sends] == [
        None, {"path": str(picture_world["chart"]), "kind": "image", "caption": None}], sends
    assert sends[0]["text"] == ("Cronjob Response: chart\n(job_id: c3d4e5f6a1b2)\n-------------\n\n"
                                "Here is this week's chart.\n\n"
                                "To stop or manage this job, send me a new message (e.g. \"stop reminder chart\").")
    assert all(s["chat"] == "home" for s in sends)


def test_a_webhook_route_fires_a_job_now_and_status_says_the_gateway_runs_cron(world: dict[str, Any]) -> None:
    """`main`'s webhook `cron_job` route (`gateway/platforms/webhook.py` `_handle_cron_trigger`): a signed
    event answers 202 at once and the job (not yet due) runs now, once, its prompt carrying the event
    as run context, and its answer is delivered where the job says; `hermes gateway status` and
    `gateway_state.json` say this gateway runs the profile's cron jobs."""
    sys.path.insert(0, str(REPO / "tests" / "integration"))
    from webhook_standin import post

    home: Path = world["home"]
    later = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=3)
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [_record("a1b2c3d4e5f6", "inbox", later)]}))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with (home / "config.yaml").open("a") as config:
        config.write(f"platforms:\n  webhook:\n    extra:\n      host: 127.0.0.1\n      port: {port}\n"
                     "      secret: s3cret\n      routes:\n        deploys:\n          signature: generic\n"
                     "          prompt: 'Deploy {service} finished'\n          cron_job: inbox\n")
    with (home / ".env").open("a") as env:
        env.write("WEBHOOK_ENABLED=true\n")
    chat = world["launch"]()
    deadline = time.monotonic() + 30
    while (status := post(port, "deploys", {"service": "api"}, scheme="v2"))[0] == 0:
        assert time.monotonic() < deadline, "the webhook listener never came up"
        time.sleep(0.1)
    assert status == (202, {"status": "accepted", "route": "deploys", "cron_job": "inbox", "event": "unknown",
                            "delivery_id": status[1]["delivery_id"]})
    sends = chat.until_sent(60)
    assert len(sends) == 1 and "Three new emails, none urgent." in sends[0]["text"]
    user = _model_calls(world["log"])[0]["messages"][-1]["content"]
    user = user if isinstance(user, str) else "".join(p.get("text", "") for p in user)
    assert "## Run Context\nThis run was triggered by webhook event 'unknown' on route 'deploys' (not the schedule)." \
        "\n\nDeploy api finished" in user
    stored = json.loads((home / "cron" / "jobs.json").read_text())["jobs"][0]
    deadline = time.monotonic() + 10
    while "manual_run_at" in stored and time.monotonic() < deadline:
        time.sleep(0.1)
        stored = json.loads((home / "cron" / "jobs.json").read_text())["jobs"][0]
    assert "manual_run_at" not in stored and stored["next_run_at"] == later.isoformat()   # the slot it borrowed
    state = json.loads((home / "gateway_state.json").read_text())
    assert state["cron"] == {"default": "running"}
    shown = subprocess.run([HERMES, "gateway", "status"], env=world["env"], cwd=home, capture_output=True, text=True)
    assert "  Cron jobs: run here for default\n" in shown.stdout, shown.stdout


@pytest.mark.parametrize("workdir", ["", "project", "home"], ids=["no-workdir", "workdir", "workdir-is-home"])
def test_a_job_reads_project_files_only_in_its_workdir_and_soul_always(world: dict[str, Any], tmp_path: Path,
                                                                       workdir: str) -> None:
    """`main` #9441 (cron/scheduler.py `skip_context_files=not bool(workdir)`, `load_soul_identity=True`): a job
    without a workdir runs in the home and must not carry the home's AGENTS.md (a job relaying its output leaked
    it); a job with one reads that project's files. SOUL.md is the profile's identity either way."""
    home: Path = world["home"]
    (home / "SOUL.md").write_text("You are SOUL-MARK, the profile's persona.\n")
    (home / "AGENTS.md").write_text("HOME-AGENTS-MARK: rules that belong to no project.\n")
    project = tmp_path / "project"
    project.mkdir()
    (project / "AGENTS.md").write_text("PROJECT-AGENTS-MARK: this project's rules.\n")
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    # a workdir that happens to be where the scheduler runs (the home) is still a configured workdir (main keys on
    # the setting, not on the directory differing)
    chosen = {"": None, "project": str(project), "home": str(home)}[workdir]
    job = _record("c3d4e5f6a1b2", "inbox", due, workdir=chosen)
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [job], "updated_at": due.isoformat()}, indent=2))

    chat = world["launch"]()
    assert len(chat.until_sent(60)) == 1
    calls = _model_calls(world["log"])
    assert len(calls) == 1
    system = calls[0]["messages"][0]
    assert system["role"] == "system"
    text = system["content"] if isinstance(system["content"], str) else "".join(
        p.get("text", "") for p in system["content"])
    assert "SOUL-MARK" in text
    assert ("HOME-AGENTS-MARK" in text) is (workdir == "home")
    assert ("PROJECT-AGENTS-MARK" in text) is (workdir == "project")
