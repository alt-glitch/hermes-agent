"""What the Desktop reports about itself over the real wire (`python -m hermes.rpc --stdio`), counted as
`main` counts it (`hermes_cli/observability/shared_metrics_desktop.py`, `tui_gateway/methods_shared_metrics.py`):

- nothing counts before an opt-in, and a finished day is then kept by the client (`recorded: false`);
- an area counts once per UTC day, in `main`'s words (an unknown settings view reads `settings_other`);
- a friction detail outside its own kind's set reads `other`; one pair counts at most 50 times a day;
- a first-run step counts once per profile, and again after an opt-out and a new opt-in (`main`
  purges the latches when collection is turned off);
- a finished day of long frames counts in that day's period, once however often it is resent; a visible
  day without a long frame is one `none` row; a day older than the client keeps, or a malformed one, is
  settled without counting.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.store.metrics import FRICTION_DAILY_CAP, MetricsStore

YES = {"enabled": True, "send": False}


def _rows(home: Path) -> dict[tuple[str, str, str], int]:
    return {(day, name, json.dumps(dims, sort_keys=True)): value
            for day, name, dims, value, _packaged in MetricsStore(home).counters()}


def test_nothing_counts_before_an_opt_in_and_the_client_keeps_its_day(tmp_path: Path) -> None:
    client = Client(tmp_path)
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    try:
        client.ok("shared_metrics.desktop_feature_use", {"area": "kanban"})
        client.ok("shared_metrics.desktop_friction", {"friction": "renderer_crash", "detail": "oom"})
        client.ok("shared_metrics.desktop_onboarding", {"step": "consent", "event": "completed"})
        day = {"day": yesterday, "frames": [{"bucket": "1s_to_5s", "count": 2}], "visible_ms": 60_000}
        assert client.ok("shared_metrics.desktop_long_frames", day) == {"recorded": False}
    finally:
        client.close()
    assert not (tmp_path / "telemetry" / "shared_metrics" / "metrics.sqlite3").exists()


def test_each_desktop_fact_counts_in_mains_words_and_latches(tmp_path: Path) -> None:
    client = Client(tmp_path)
    today = datetime.now(UTC).date()
    yesterday = (today - timedelta(days=1)).isoformat()
    try:
        client.ok("shared_metrics.set", YES)
        for area in ("kanban", "kanban", "settings_a_view_main_lacks", "a-page-main-lacks"):
            client.ok("shared_metrics.desktop_feature_use", {"area": area})
        client.ok("shared_metrics.desktop_friction", {"friction": "renderer_crash", "detail": "gte_5s"})
        for _ in range(FRICTION_DAILY_CAP + 5):
            client.ok("shared_metrics.desktop_friction", {"friction": "slow_frame", "detail": "1s_to_5s"})
        client.ok("shared_metrics.desktop_onboarding", {"step": "consent", "event": "completed"})
        client.ok("shared_metrics.desktop_onboarding", {"step": "consent", "event": "completed"})

        day = {"day": yesterday, "visible_ms": 40 * 60_000,
               "frames": [{"bucket": "1s_to_5s", "count": 2}, {"bucket": "1s_to_5s", "count": 1},
                          {"bucket": "50ms_to_100ms", "count": 7}]}
        assert client.ok("shared_metrics.desktop_long_frames", day) == {"recorded": True}
        assert client.ok("shared_metrics.desktop_long_frames", day) == {"recorded": True}   # a resend
        clean = {"day": (today - timedelta(days=2)).isoformat(), "frames": [], "visible_ms": 10 * 60_000}
        assert client.ok("shared_metrics.desktop_long_frames", clean) == {"recorded": True}
        stale = {"day": (today - timedelta(days=30)).isoformat(), "frames": [{"bucket": "gte_5s", "count": 1}],
                 "visible_ms": 60_000}
        assert client.ok("shared_metrics.desktop_long_frames", stale) == {"recorded": True}
        malformed = {"day": "yesterday", "frames": [{"bucket": "gte_5s", "count": 1}], "visible_ms": 60_000}
        assert client.ok("shared_metrics.desktop_long_frames", malformed) == {"recorded": True}
    finally:
        client.close()
    rows = _rows(tmp_path)
    now = today.isoformat()
    assert rows[(now, "hermes.desktop.feature_use", '{"area": "kanban"}')] == 1
    assert rows[(now, "hermes.desktop.feature_use", '{"area": "settings_other"}')] == 1
    assert rows[(now, "hermes.desktop.feature_use", '{"area": "other"}')] == 1
    assert rows[(now, "hermes.desktop.friction", '{"detail": "other", "kind": "renderer_crash"}')] == 1
    assert rows[(now, "hermes.desktop.friction", '{"detail": "1s_to_5s", "kind": "slow_frame"}')] == FRICTION_DAILY_CAP
    assert rows[(now, "hermes.desktop.onboarding", '{"event": "completed", "step": "consent"}')] == 1
    frames = {(d, dims): v for (d, name, dims), v in rows.items() if name == "hermes.desktop.long_frames.sum"}
    assert frames == {
        (yesterday, '{"frame_bucket": "1s_to_5s", "visible_minutes_bucket": "30m_to_2h"}'): 3,
        (yesterday, '{"frame_bucket": "50ms_to_100ms", "visible_minutes_bucket": "30m_to_2h"}'): 7,
        (clean["day"], '{"frame_bucket": "none", "visible_minutes_bucket": "5m_to_30m"}'): 1,
    }


def test_an_opt_out_forgets_the_first_run_steps(tmp_path: Path) -> None:
    client = Client(tmp_path)
    step = {"step": "first_message", "event": "reached"}
    try:
        client.ok("shared_metrics.set", YES)
        client.ok("shared_metrics.desktop_onboarding", step)
        client.ok("shared_metrics.desktop_onboarding", step)
    finally:
        client.close()   # the recorder writes its queue before the profile answers again
    client = Client(tmp_path)
    try:
        client.ok("shared_metrics.set", {"enabled": False})
        client.ok("shared_metrics.set", YES)
        client.ok("shared_metrics.desktop_onboarding", step)
    finally:
        client.close()
    counted = sum(v for (_d, name, _dims), v in _rows(tmp_path).items() if name == "hermes.desktop.onboarding")
    assert counted == 2
