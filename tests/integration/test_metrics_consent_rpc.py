"""The shared-metrics consent over the real wire (`python -m hermes.rpc --stdio`), as the desktop's settings
page and first-run strip use it (`main`'s `tui_gateway/methods_shared_metrics.py`): the answer is the
profile's two config.yaml keys plus the offer version, sending never outlives collection, every answer
reconciles the store's send window at once, and only a consented profile counts anything."""

import sqlite3
from pathlib import Path

import yaml
from tests.integration.test_rpc_settings import Client


def _section(home: Path) -> dict:
    return yaml.safe_load((home / "config.yaml").read_text())["telemetry"]["shared_metrics"]


def _windows(home: Path) -> list[tuple]:
    with sqlite3.connect(home / "telemetry" / "shared_metrics" / "metrics.sqlite3") as db:
        return db.execute("SELECT opened_at, closed_at FROM send_consent_windows").fetchall()


def _counted(home: Path) -> list[tuple]:
    path = home / "telemetry" / "shared_metrics" / "metrics.sqlite3"
    if not path.exists():
        return []
    with sqlite3.connect(path) as db:
        return db.execute("SELECT metric_name, dimensions_json, value FROM counter_aggregates"
                          " ORDER BY metric_name").fetchall()


def test_status_reads_an_unanswered_profile_and_set_writes_both_keys(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("model: {provider: openrouter, default: some/model}\n")
    client = Client(tmp_path)
    try:
        assert client.ok("shared_metrics.status") == {"enabled": False, "send": False, "decided": False,
                                                      "reask": False}
        answer = client.ok("shared_metrics.set", {"enabled": True, "send": True, "first_run": True})
        assert answer == {"enabled": True, "send": True, "decided": True, "reask": False}
        assert _section(tmp_path) == {"enabled": True, "send": True, "offer_version": 2}
        [(opened, closed)] = _windows(tmp_path)
        assert opened and closed is None
        assert ("hermes.setup.completed", '{"provider":"openrouter","surface":"desktop"}', 1) in _counted(tmp_path)
        client.ok("shared_metrics.slash_command", {"command": "/compress now"})
        client.ok("shared_metrics.slash_command", {"command": "my-private-skill do it"})
        client.ok("shared_metrics.startup_latency", {"surface": "desktop", "elapsed_ms": 700, "launch_id": "a"})
        client.ok("shared_metrics.startup_latency", {"surface": "desktop", "elapsed_ms": 700, "launch_id": "a"})
        rows = _counted(tmp_path)
        assert ("hermes.slash_command.count", '{"command":"compress","execution_surface":"tui"}', 1) in rows
        assert ("hermes.slash_command.count", '{"command":"unknown","execution_surface":"tui"}', 1) in rows
        assert ("hermes.startup.latency", '{"latency_bucket":"500ms_to_1s","surface":"desktop_attach"}', 1) in rows
        assert "private" not in str(rows)

        off = client.ok("shared_metrics.set", {"enabled": False, "send": True})
        assert off == {"enabled": False, "send": False, "decided": True, "reask": False}
        assert _section(tmp_path) == {"enabled": False, "send": False, "offer_version": 2}
        [(_opened, closed)] = _windows(tmp_path)
        assert closed is not None   # the window closed with the answer, not at the next turn
        before = _counted(tmp_path)
        client.ok("shared_metrics.slash_command", {"command": "/compress"})
        assert _counted(tmp_path) == before   # collection off: nothing more is counted
    finally:
        client.close()


def test_collect_only_is_not_a_sending_answer_and_an_old_no_is_asked_again(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n")
    client = Client(tmp_path)
    try:
        # A "No thanks" saved before offer version 2 may never have been seen.
        assert client.ok("shared_metrics.status") == {"enabled": False, "send": False, "decided": False,
                                                      "reask": True}
        answer = client.ok("shared_metrics.set", {"enabled": True, "send": False})
        assert answer == {"enabled": True, "send": False, "decided": True, "reask": False}
        assert _section(tmp_path) == {"enabled": True, "send": False, "offer_version": 2}
        assert _windows(tmp_path) == []   # collection without sending opens no send window
    finally:
        client.close()
