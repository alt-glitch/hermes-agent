"""`hermes.model_switch.count` over the real wire (`python -m hermes.rpc --stdio`): a conversation moved to
another model by the desktop's picker or a typed `/model` (`sessions.update`) counts one switch, from and to
the providers' public names, on the conversation's surface, and `main`'s `switch_away` friction against the
model it left (`main`'s `shared_metrics_events.record_model_switch`). Choosing the model it already runs
counts nothing; a user-named model never leaves."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from tests.integration.test_rpc_session_actions import TIP, _chat
from tests.integration.test_rpc_settings import Client

from hermes.store.sessions import open_state

CONFIG = ("model:\n  provider: custom\n  default: my-private-model\n  api_key: test\n"
          "  base_url: http://127.0.0.1:9/v1\n"
          "telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n    offer_version: 2\n")


def rows(home: Path, metric: str) -> Counter:
    path = home / "telemetry" / "shared_metrics" / "metrics.sqlite3"
    if not path.exists():
        return Counter()
    with closing(sqlite3.connect(path)) as db:
        found = db.execute("SELECT dimensions_json, value FROM counter_aggregates WHERE metric_name = ?",
                           (metric,)).fetchall()
    return Counter({tuple(sorted(json.loads(dims).items())): value for dims, value in found})


def test_a_picked_model_counts_a_switch_and_the_friction_against_the_one_left(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(CONFIG)
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    with closing(Client(tmp_path)) as client:
        client.ok("sessions.update", {**TIP, "model": {"provider": "openrouter", "model": "openai/gpt-5"}})
        client.ok("sessions.update", {**TIP, "model": {"provider": "openrouter", "model": "openai/gpt-5"}})
    assert rows(tmp_path, "hermes.model_switch.count") == Counter({tuple(sorted({
        "execution_surface": "desktop", "from_provider": "custom", "to_provider": "openrouter"}.items())): 1})
    assert rows(tmp_path, "hermes.model_friction.count") == Counter({tuple(sorted({
        "model": "custom", "provider": "custom", "signal": "switch_away"}.items())): 1})
    assert "my-private-model" not in str(rows(tmp_path, "hermes.model_friction.count"))
