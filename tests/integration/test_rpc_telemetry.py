"""The `shared_metrics.*` methods against a real server process and a real home: the Desktop's answer
lands in config.yaml exactly as the terminal writes it, and each reported fact is counted only when the
profile opted in, in `main`'s closed vocabulary."""

import json
import os
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tests.integration.test_rpc_settings import Client

from hermes.telemetry.store import Store


class DesktopClient(Client):
    """`Client`, introduced as the Desktop (a slash command's surface is the connection's client)."""

    def __init__(self, home: Path) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", HERMES_BUNDLED_SKILLS=str(home / "no-bundled-skills"))
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=home)
        self.next_id = 0
        self.events: list[dict[str, Any]] = []
        assert "result" in self.call("hello", {"protocol": 1, "client": "desktop"})


def rows(home: Path) -> dict[tuple[str, str], int]:
    return {(metric, json.dumps(dims, sort_keys=True)): value for _d, metric, dims, value, _p in Store(home).counters()}


def test_the_desktop_answer_is_the_terminals_answer(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("model:\n  provider: openrouter\n  default: x\n")
    with closing(DesktopClient(tmp_path)) as client:
        assert client.ok("shared_metrics.status") == {"enabled": False, "send": False, "decided": False,
                                                      "reask": False}
        # Sending cannot outlive collection.
        assert client.ok("shared_metrics.set", {"enabled": False, "send": True}) == \
            {"enabled": False, "send": False, "decided": True, "reask": False}
        assert client.ok("shared_metrics.set", {"enabled": True, "send": True, "first_run": True})["send"] is True
    text = (tmp_path / "config.yaml").read_text()
    assert "enabled: true" in text and "send: true" in text and "offer_version: 2" in text
    counted = rows(tmp_path)
    assert counted[("hermes.setup.completed", '{"provider": "openrouter", "surface": "desktop"}')] == 1
    assert counted[("hermes.install.milestone", '{"install_age_bucket": "unknown", "milestone": "setup_completed"}')] \
        == 1


def test_reported_facts_count_only_after_an_opt_in(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("model:\n  provider: custom\n")
    with closing(DesktopClient(tmp_path)) as client:
        client.ok("shared_metrics.slash_command", {"command": "model"})
        client.ok("shared_metrics.desktop_feature_use", {"area": "kanban"})
        assert client.ok("shared_metrics.desktop_daily", {"day": "2026-12-01"}) == {"recorded": False}
    assert not (tmp_path / "telemetry").exists()


def test_each_desktop_fact_is_counted_in_mains_words(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n    offer_version: 2\n")
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    with closing(DesktopClient(tmp_path)) as client:
        client.ok("shared_metrics.slash_command", {"command": "/Model gpt-5"})
        client.ok("shared_metrics.slash_command", {"command": "my-own-skill", "origin": "skill"})
        client.ok("shared_metrics.slash_command", {"command": "who-knows"})
        for _ in range(2):
            client.ok("shared_metrics.desktop_feature_use", {"area": "kanban"})
            client.ok("shared_metrics.startup_latency", {"surface": "desktop", "elapsed_ms": 2400, "launch_id": "a"})
            client.ok("shared_metrics.desktop_onboarding", {"step": "consent", "event": "completed"})
        client.ok("shared_metrics.desktop_friction", {"friction": "renderer_crash", "detail": "gte_5s"})
        client.ok("shared_metrics.update_run", {"outcome": "failed", "failed_stage": "download", "duration_ms": 45000,
                                                "mode": "package"})
        day = {"day": yesterday, "modes": [{"mode": "sessions", "active_ms": 600000, "messages_sent": 4},
                                           {"mode": "bots"}], "bot_count": 2}
        assert client.ok("shared_metrics.desktop_daily", day) == {"recorded": True}
        assert client.ok("shared_metrics.desktop_daily", day) == {"recorded": True}
        frames = {"day": yesterday, "frames": [{"bucket": "250ms_to_1s", "count": 3}], "visible_ms": 4000000}
        assert client.ok("shared_metrics.desktop_long_frames", frames) == {"recorded": True}
        connections = {"day": yesterday, "inventory": {"saved_ssh": 2, "token_auth": 1}, "used_kinds": ["local"],
                       "used_count": 1, "switches": [{"kind": "ssh", "trigger": "switch", "outcome": "ok", "count": 3}]}
        assert client.ok("shared_metrics.desktop_connections", connections) == {"recorded": True}
        refused = client.call("shared_metrics.desktop_feature_use", {"area": "a-word-main-never-sends"})
        assert "error" in refused
    counted = rows(tmp_path)
    assert counted[("hermes.slash_command.count", '{"command": "model", "execution_surface": "desktop"}')] == 1
    assert counted[("hermes.slash_command.count", '{"command": "skill", "execution_surface": "desktop"}')] == 1
    assert counted[("hermes.slash_command.count", '{"command": "unknown", "execution_surface": "desktop"}')] == 1
    assert counted[("hermes.desktop.feature_use", '{"area": "kanban"}')] == 1
    assert counted[("hermes.startup.latency", '{"latency_bucket": "2s_to_5s", "surface": "desktop_attach"}')] == 1
    assert counted[("hermes.desktop.onboarding", '{"event": "completed", "step": "consent"}')] == 1
    assert counted[("hermes.desktop.friction", '{"detail": "other", "kind": "renderer_crash"}')] == 1
    update = {"apply_mode": "package", "duration_bucket": "30s_to_2m", "failed_stage": "download",
              "failure_class": "unknown", "from_version_age_bucket": "unknown", "kind": "desktop", "outcome": "failed"}
    assert counted[("hermes.update.run", json.dumps(update, sort_keys=True))] == 1
    mode = {"active_minutes_bucket": "5m_to_30m", "bot_count_bucket": "2", "messages_sent_bucket": "3_to_5",
            "mode": "sessions"}
    assert counted[("hermes.desktop.mode_use", json.dumps(mode, sort_keys=True))] == 1
    assert not any(json.loads(k[1]).get("mode") == "bots" for k in counted if k[0] == "hermes.desktop.mode_use")
    assert counted[("hermes.desktop.long_frames.sum",
                    '{"frame_bucket": "250ms_to_1s", "visible_minutes_bucket": "30m_to_2h"}')] == 3
    switch = {"count_bucket": "3_to_5", "kind": "ssh", "outcome": "ok", "trigger": "switch"}
    assert counted[("hermes.desktop.connection_switch", json.dumps(switch, sort_keys=True))] == 1
    inventory = next(json.loads(k[1]) for k in counted if k[0] == "hermes.desktop.connections")
    assert (inventory["saved_total_bucket"], inventory["saved_ssh_bucket"], inventory["remote_auth"],
            inventory["used_local"]) == ("3_to_5", "2", "token", "yes")
    days = {day for day, metric, _d, _v, _p in Store(tmp_path).counters() if metric == "hermes.desktop.mode_use"}
    assert days == {yesterday}
