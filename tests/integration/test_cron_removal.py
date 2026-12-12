"""Delete with Undo retains a whole record and its outputs through crashes or stale client calls."""
import json
from pathlib import Path

import pytest
from tests.integration import test_rpc_settings as rpc

from hermes.core import clock, fs, ids
from hermes.core.home import Home
from hermes.cron import notepad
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


@pytest.mark.parametrize("expire", [True, False])
def test_failed_finalization_keeps_the_output_and_notepad_for_undo(
    home: Path, client: rpc.Client, monkeypatch: pytest.MonkeyPatch, expire: bool
) -> None:
    path, args = _prepare(home, client)
    store = jobs.Store(Home.at(home), clock.now)
    key = ids.job_id(args["id"])
    output = store.output_dir(key) / "report.md"
    output.parent.mkdir(parents=True)
    output.write_text("latest report")
    note_db = store.cron_dir / "notepad.db"
    notepad.put(note_db, key, "cursor", "42", clock.now().isoformat())
    client.ok("cron.removal", {**args, "action": "hold"})
    held = path.read_bytes()

    def interrupted(*_args: object, **_kwargs: object) -> None:
        raise OSError("jobs file write interrupted")

    with monkeypatch.context() as failing:
        failing.setattr(fs, "atomic_write", interrupted)
        with pytest.raises(OSError, match="jobs file write interrupted"):
            if expire:
                removal.expire(store, clock.now().timestamp() + 30)
            else:
                removal.change(store, key, "commit", args["revision"], args["token"])

    assert path.read_bytes() == held
    assert output.exists(), "the still-recoverable job lost its output"
    assert notepad.get(note_db, key, "cursor") == "42"
    assert client.ok("cron.removal", {**args, "action": "undo"})["status"] == "restored"
    assert output.read_text() == "latest report"
