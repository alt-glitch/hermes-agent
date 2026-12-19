"""The mobile connector's follow-up reply runs: a device request the phone answered after the turn ended becomes a job
that the gateway runs with only the device tools, whose answer reaches the phone as a "Device update" (main's
device/continuation.py job and push/adapter.py `_build_payload`).

A paired profile (stand-in relay) with the connector enabled; a phone shares its location, the agent asked for it and
the phone answered late. The connector's real code, on the real plugin host, hands the reply to the scheduler
(`Followups.reconcile` -> `plugin.cron.ensure`); the job it made is then brought forward to now (it waits a minute),
and `hermes gateway run` runs it against a scripted model that reads the request's result and answers.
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
from tests.differential.test_plugins_mobile_push_vs_main import PLUGIN, Relay, _paired, opened
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.core.home import Home
from hermes.plugins import Plugins

HERMES = str(Path(sys.executable).parent / "hermes")
PORT = Path(__file__).resolve().parents[2] / "plugins" / "hermes-mobile-app-connector"
LOADED = testing.load(PORT)
TOKEN = "t" * 40
ANSWER = "You are near the river, in London."
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]


@pytest.fixture
def relay() -> Iterator[Relay]:
    server = Relay()
    yield server
    server.server.shutdown()
    server.server.server_close()


def _answered_late(home: Path) -> str:
    """A location request the phone claimed and answered after the agent's turn, with its reply noted."""
    bridge: Any = import_module(f"{LOADED.package}.bridge")
    store = bridge.open_store(home, "default")
    store.register("phone-1", "Ada's phone", ["location.read"], TOKEN, {"calendar_ids": [], "health_metrics": []}, [])
    request = store.request("location.current", {}, device="phone-1")
    store.defer_reply(request["id"], "Where am I?", str(home))
    [claimed] = store.claim("phone-1", TOKEN)
    store.complete("phone-1", TOKEN, request["id"], claimed["lease"],
                   {"status": "succeeded", "latitude": 51.5, "longitude": -0.12, "accuracy": 12,
                    "observed_at": "2026-12-13T10:00:00Z"})
    return request["id"]


def _scheduled(home: Path) -> dict[str, Any]:
    with closing(Plugins.open(Home.at(home), {"TZ": "UTC"})) as plugins:
        handle = plugins.activation("hermes-mobile-app-connector").handle
        continuation: Any = import_module(f"{LOADED.package}.continuation")
        bridge: Any = import_module(f"{LOADED.package}.bridge")
        assert continuation.Followups(handle).reconcile(bridge.open_store(home, "default"))
    [job] = json.loads((home / "cron" / "jobs.json").read_text())["jobs"]
    return job


def test_a_late_device_answer_comes_back_as_a_device_update(tmp_path: Path, relay: Relay) -> None:
    home = tmp_path / "home"
    _paired(home, relay)
    request_id = _answered_late(home)
    looked = ["terminal", "file", "web", "browser", "memory", "skill", "mobile"]   # at most 7 per search
    steps = [{"tool_calls": [{"name": "tool_search", "arguments": {"queries": looked, "limit": 50}}]},
             {"tool_calls": [{"name": "tool_call", "arguments": {"calls": [
                 {"name": "terminal", "arguments": {"command": "echo reached"}}]}}]},
             {"tool_calls": [{"name": "mobile_request_result", "arguments": {"request_id": request_id}}]},
             {"text": ANSWER}]
    model = fake_provider.serve(steps, tmp_path / "model.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    job = _scheduled(home)
    assert (job["name"], job["deliver"], job["enabled_toolsets"]) == (
        f"hermes-mobile-device-access-{request_id}", "push", ["mobile_device"])
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [{**job, "next_run_at": due.isoformat()}]}))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
    relay.arrived.clear()
    gateway = subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        assert relay.arrived.wait(120), "the follow-up never reached the relay"
        until(lambda: _outcome(home, job["id"]) == "delivered", timeout=10, why="the run was not booked as delivered")
    finally:
        gateway.terminate()
        gateway.wait(timeout=60)
        model.shutdown()
        model.server_close()
    calls = [json.loads(line)["body"] for line in (tmp_path / "model.jsonl").read_text().splitlines()]
    calls = [body for body in calls if body.get("tools")]
    # Only the device tools: whatever the run searches for, it finds only them, and another tool is refused.
    found = json.loads(calls[1]["messages"][-1]["content"])
    names = {name for hit in found["results"] for name in hit["matches"]}
    assert names and all(name.startswith("mobile_") for name in names), found
    refused = json.loads(calls[2]["messages"][-1]["content"])
    assert refused == {"error": "'terminal' is not available in this execution context. Don't retry it — state the "
                                "assumption and proceed with the work."}
    result = json.loads(calls[3]["messages"][-1]["content"])  # the agent read the phone's answer
    assert (result["status"], result["result"]["latitude"]) == ("succeeded", 51.5)
    assert relay.paths == ["/notify"], relay.paths   # a scheduled run is not on the Live Activity
    [note] = [opened(sent) for sent in relay.received]
    private = note["private"]
    assert (private["title"], private["subtitle"], private["body"], note["public"]["kind"]) == (
        "Hermes", "Device update", ANSWER, "delivery")
    with closing(sqlite3.connect(home / "state.db")) as db:   # it opens the run's own conversation, nothing filed
        assert db.execute("SELECT id, source FROM sessions").fetchall() == [(private["hermes"]["session_id"], "cron")]


def _outcome(home: Path, job_id: str) -> str | None:
    try:
        with sqlite3.connect(home / "cron" / "executions.db") as db:
            row = db.execute("SELECT delivery_outcome FROM executions WHERE job_id = ?", (job_id,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None
