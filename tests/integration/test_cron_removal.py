"""Delete with Undo retains a whole record and its outputs through crashes or stale client calls."""
import json
from pathlib import Path

import pytest
from tests.integration import test_rpc_settings as rpc

from hermes.core import clock
from hermes.core.home import Home
from hermes.tools.scheduling import jobs, removal

home, client = rpc.home, rpc.client


def _prepare(home: Path, client: rpc.Client) -> tuple[Path, dict[str, str]]:
    path = home / "cron/jobs.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"metadata": 45, "jobs": [
        {"id": "bill", "name": "Receipts", "prompt": "check", "state": "paused", "enabled": False,
         "repeat": {"completed": 4, "times": 8}, "plugin_details": {"account": "expenses"}},
        {"id": "two", "name": "Next", "state": "scheduled", "enabled": True},
    ]}))
    options = client.ok("cron.list")["options"][0]
    return path, {"id": "bill", "revision": options["revision"], "token": "clicked"}


def test_hold_can_be_retried_and_undone_without_losing_data(home: Path, client: rpc.Client) -> None:
    path, args = _prepare(home, client)
    original = json.loads(path.read_text())
    held = client.ok("cron.removal", {**args, "action": "hold"})
    assert held["status"] == "held"
    assert [j["name"] for j in client.ok("cron.list")["jobs"]] == ["Next"]
    assert client.ok("cron.removal", {**args, "action": "hold"})["remaining_ms"] <= held["remaining_ms"]
    assert client.fails("cron.removal", {**args, "action": "commit", "token": "another"}) == "conflict"
    assert client.ok("cron.removal", {**args, "action": "undo"})["status"] == "restored"
    assert client.ok("cron.removal", {**args, "action": "undo"})["status"] == "restored"
    restored = json.loads(path.read_text())
    assert restored["metadata"] == original["metadata"] and restored["jobs"] == original["jobs"]
    assert "pending_removals" not in restored
    assert client.fails("cron.removal", {**args, "action": "commit"}) == "conflict"


def test_stale_approval_cannot_delete_a_changed_job_or_overwrite_a_replacement(home: Path, client: rpc.Client) -> None:
    path, args = _prepare(home, client)
    body = json.loads(path.read_text())
    body["jobs"][0]["prompt"] = "changed from another window"
    path.write_text(json.dumps(body))
    assert client.fails("cron.removal", {**args, "action": "hold"}) == "conflict"
    args["revision"] = client.ok("cron.list")["options"][0]["revision"]
    client.ok("cron.removal", {**args, "action": "hold"})
    body = json.loads(path.read_text())
    body["jobs"].append({"id": "bill", "name": "New"})
    path.write_text(json.dumps(body))
    assert client.fails("cron.removal", {**args, "action": "undo"}) == "conflict"
    client.ok("cron.removal", {**args, "action": "commit"})
    assert json.loads(path.read_text())["jobs"][-1]["name"] == "New"


@pytest.mark.parametrize("dismiss", [True, False])
def test_expiry_or_dismissal_finalizes_deleted_job(home: Path, client: rpc.Client, dismiss: bool) -> None:
    path, args = _prepare(home, client)
    output = home / "cron/output/bill"
    output.mkdir(parents=True)
    (output / "report.md").write_text("retained during undo")
    client.ok("cron.removal", {**args, "action": "hold"})
    assert output.exists()
    if dismiss:
        assert client.ok("cron.removal", {**args, "action": "commit"})["status"] == "removed"
    else:
        store = jobs.Store(Home.at(home), clock.now)
        removal.expire(store, clock.now().timestamp() + 30)
    assert not output.exists()
    assert "pending_removals" not in json.loads(path.read_text())
    assert client.fails("cron.removal", {**args, "action": "undo"}) == "conflict"
