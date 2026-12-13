"""Shared metrics against `main` (`hermes_cli/observability/`): the same actions through both trees
leave the same consent in `config.yaml`, the same counter rows (for every counter this build records),
packages each side can make from the other's store, and the same request at a local stand-in for the
telemetry service. Nothing reaches the real endpoint: both homes name the stand-in or nothing.

Known differences, each a case of sending less: a one-shot turn's time to first token reads `unknown`
here (the turn shows nothing, so the host never sees the stream start; `main` times it in the
transport), and the counters this build does not record yet are left out of the comparison (the
mapping table in `notes/plans/desktop-v1-telem.md` lists them)."""

import gzip
import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.integration.standin_http import Reply, StandIn
from tests.integration.test_rpc_telemetry import DesktopClient

from hermes.core.config.store import ConfigStore
from hermes.telemetry.consent import Consent, save
from hermes.telemetry.sender import Sender, post
from hermes.telemetry.store import COUNTERS, Store

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
BASELINE = Path("/home/dev/workspaces/_refs/hermes-baseline")
OURS = frozenset(metric.wire for metric in COUNTERS)
PATH = "/telemetry.nousresearch.com/v1/telemetry"
ON = "telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n    offer_version: 2\n"


def main_python(home: Path, code: str, payload: object = None) -> Any:
    """Run *code* in `main`'s interpreter with HERMES_HOME=*home*; it prints one JSON document last."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") and k != "PYTHONPATH"}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), BENCH_CWD=str(BASELINE), TZ="UTC")
    proc = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), "-c", code], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def rows(home: Path, metrics: frozenset[str] = OURS) -> dict[tuple[str, str], int]:
    """(metric, dimensions) -> value, for the given counters, from a home's store as SQLite holds it."""
    path = home / "telemetry" / "shared_metrics" / "metrics.sqlite3"
    with closing(sqlite3.connect(path)) as conn:
        found = conn.execute("SELECT metric_name, dimensions_json, value FROM counter_aggregates").fetchall()
    out: dict[tuple[str, str], int] = {}
    for metric, dims, value in found:
        if metric in metrics:
            key = (metric, json.dumps(json.loads(dims), sort_keys=True))
            out[key] = out.get(key, 0) + value
    return out


def turn_rows(counted: dict[tuple[str, str], int]) -> dict[tuple[str, str], int]:
    """A turn's rows as both trees can agree on them: the time to first token masked, a token sum's
    amount masked (each tree's prompt differs by a few tokens: not telemetry), and the messaging
    gateway's own boot, which `main` starts beside a one-shot, left out."""
    out = {}
    for (metric, dims), value in counted.items():
        data = json.loads(dims)
        if data.get("surface") == "gateway_boot":
            continue
        if "ttft_bucket" in data:
            data["ttft_bucket"] = "*"
        out[(metric, json.dumps(data, sort_keys=True))] = 0 if metric == "hermes.model_tokens.sum" else value
    return out


# -- a turn ----------------------------------------------------------------------------------------------

READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
TURNS = {
    "answer": [{"text": "hello there"}],
    "tool": [READ, {"text": "read it"}],
    "refused": [{"status": 400, "error": "bad request: nope"}],
}


@pytest.mark.parametrize("case", sorted(TURNS))
def test_a_turn_is_counted_as_main_counts_it(tmp_path: Path, case: str) -> None:
    def prepare(work: Path) -> None:
        (work / "a.txt").write_text("x\n")

    oneshot.invoke("main", tmp_path, "go", TURNS[case], ON, prepare)
    oneshot.invoke("ours", tmp_path, "go", TURNS[case], ON, prepare)
    mains, ours = rows(tmp_path / "main" / "home"), rows(tmp_path / "ours" / "home")
    assert turn_rows(ours) == turn_rows(mains)
    assert {json.loads(k[1])["ttft_bucket"] for k in ours if k[0] == "hermes.model_route.count"} <= {"unknown"}


# -- the answer ------------------------------------------------------------------------------------------

_MAIN_CONSENT = """
import json, sys
from hermes_cli.config import read_raw_config
from hermes_cli.observability.shared_metrics_consent import consent_state, save_consent
from hermes_cli.observability.shared_metrics import SharedMetricsStore
job = json.load(sys.stdin)
states = [consent_state(raw) for raw in job["raws"]]
for enabled, send in job["answers"]:
    save_consent(enabled, send)
section = read_raw_config().get("telemetry", {}).get("shared_metrics", {})
with SharedMetricsStore()._connection() as conn:
    windows = [list(r) for r in conn.execute("SELECT closed_at IS NULL FROM send_consent_windows ORDER BY rowid")]
print(json.dumps({"states": states, "section": section, "windows": windows}))
"""

RAWS = [
    {}, {"telemetry": None}, {"telemetry": {"shared_metrics": "yes"}},
    {"telemetry": {"shared_metrics": {"enabled": True, "send": True, "offer_version": 2}}},
    {"telemetry": {"shared_metrics": {"enabled": False, "send": False, "offer_version": 2}}},
    {"telemetry": {"shared_metrics": {"enabled": False, "send": False}}},
    {"telemetry": {"shared_metrics": {"enabled": False, "offer_version": 1}}},
    {"telemetry": {"shared_metrics": {"enabled": True}}},
    {"telemetry": {"shared_metrics": {"enabled": "true", "send": True}}},
    {"telemetry": {"shared_metrics": {"send": True, "offer_version": 2}}},
    {"telemetry": {"shared_metrics": {"enabled": True, "send": False, "offer_version": 2}}},
]


@pytest.mark.parametrize("answers", [[(True, True)], [(False, False)], [(True, True), (False, True)],
                                     [(False, False), (True, True), (True, True)]])
def test_an_answer_is_stored_and_read_as_main_stores_and_reads_it(tmp_path: Path, answers: list) -> None:
    for side in ("main", "ours"):
        (tmp_path / side).mkdir()
        (tmp_path / side / "config.yaml").write_text("model:\n  provider: openrouter\n")
    mains = main_python(tmp_path / "main", _MAIN_CONSENT, {"raws": RAWS, "answers": answers})
    home = tmp_path / "ours"
    for enabled, send in answers:
        save(ConfigStore(home), home, enabled, send)
    states = [Consent.of(raw) for raw in RAWS]
    assert [{"enabled": s.enabled, "send": s.send, "decided": s.decided, "reask": s.reask} for s in states] \
        == mains["states"]
    assert ConfigStore(home).user()["telemetry"]["shared_metrics"] == mains["section"]
    with Store(home).connection() as conn:
        windows = [list(r) for r in conn.execute("SELECT closed_at IS NULL FROM send_consent_windows ORDER BY rowid")]
    assert windows == mains["windows"]


# -- what the Desktop reports ----------------------------------------------------------------------------

_YESTERDAY = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
_MAIN_DESKTOP = """
import json, sys
from hermes_cli.observability import relay_shared_metrics as relay
from hermes_cli.observability.shared_metrics_desktop import (
    record_desktop_connections, record_desktop_daily, record_desktop_feature_use, record_desktop_friction,
    record_desktop_long_frames, record_desktop_onboarding)
from hermes_cli.observability.shared_metrics_events import record_setup_completed, record_slash_command
from hermes_cli.observability.shared_metrics_startup import record_rpc_startup_latency
from hermes_cli.observability.shared_metrics_update import record_desktop_update
day = json.load(sys.stdin)
record_setup_completed(surface="desktop", provider="openrouter")
for command in ("model", "skin", "who-knows"):
    record_slash_command(command=command, surface="desktop")
for _ in range(2):
    record_desktop_feature_use(area="kanban")
    record_rpc_startup_latency(client_surface="desktop", elapsed_ms=2400, launch_id="a")
    record_desktop_onboarding(step="consent", event="completed")
record_desktop_feature_use(area="settings_keys")
record_desktop_friction(kind="renderer_crash", detail="oom")
record_desktop_friction(kind="backend_disconnect", detail="network")
record_desktop_update(outcome="failed", failed_stage="download", duration_ms=45000, mechanism="electron-updater")
record_desktop_update(outcome="success", failed_stage=None, duration_ms=1000, mechanism="electron-updater")
record_desktop_daily(day=day, modes=[{"mode": "sessions", "active_ms": 600000, "messages_sent": 4},
                                     {"mode": "bots", "active_ms": 0, "messages_sent": 0}], actions=[], bot_count=2)
record_desktop_long_frames(day=day, frames=[{"bucket": "250ms_to_1s", "count": 3}], visible_ms=4000000)
record_desktop_connections(day=day, inventory={"saved_ssh": 2, "token_auth": 1, "primary_kind": "local",
                                               "launch_mode": "primary"},
                           used_kinds=["local"], used_count=1,
                           switches=[{"kind": "ssh", "trigger": "switch", "outcome": "ok", "count": 3}])
relay.shutdown_runtimes()
print(json.dumps("done"))
"""


def desktop_session(home: Path) -> None:
    with closing(DesktopClient(home)) as client:
        client.ok("shared_metrics.set", {"enabled": True, "send": False, "first_run": True})
        for command in ("model", "skin", "who-knows"):
            client.ok("shared_metrics.slash_command", {"command": command})
        for _ in range(2):
            client.ok("shared_metrics.desktop_feature_use", {"area": "kanban"})
            client.ok("shared_metrics.startup_latency", {"surface": "desktop", "elapsed_ms": 2400, "launch_id": "a"})
            client.ok("shared_metrics.desktop_onboarding", {"step": "consent", "event": "completed"})
        client.ok("shared_metrics.desktop_feature_use", {"area": "settings_keys"})
        client.ok("shared_metrics.desktop_friction", {"friction": "renderer_crash", "detail": "oom"})
        client.ok("shared_metrics.desktop_friction", {"friction": "backend_disconnect", "detail": "network"})
        client.ok("shared_metrics.update_run", {"outcome": "failed", "failed_stage": "download",
                                                "duration_ms": 45000, "mode": "package"})
        client.ok("shared_metrics.update_run", {"outcome": "success", "duration_ms": 1000, "mode": "package"})
        client.ok("shared_metrics.desktop_daily", {"day": _YESTERDAY, "bot_count": 2, "modes": [
            {"mode": "sessions", "active_ms": 600000, "messages_sent": 4}, {"mode": "bots"}]})
        client.ok("shared_metrics.desktop_long_frames", {"day": _YESTERDAY, "visible_ms": 4000000,
                                                         "frames": [{"bucket": "250ms_to_1s", "count": 3}]})
        client.ok("shared_metrics.desktop_connections", {
            "day": _YESTERDAY, "inventory": {"saved_ssh": 2, "token_auth": 1, "primary_kind": "local",
                                             "launch_mode": "primary"},
            "used_kinds": ["local"], "used_count": 1,
            "switches": [{"kind": "ssh", "trigger": "switch", "outcome": "ok", "count": 3}]})


def both_desktops(tmp_path: Path) -> tuple[Path, Path]:
    main_home, our_home = tmp_path / "main", tmp_path / "ours"
    for home in (main_home, our_home):
        home.mkdir()
        (home / "config.yaml").write_text("model:\n  provider: openrouter\n" + ON)
    main_python(main_home, _MAIN_DESKTOP, _YESTERDAY)
    desktop_session(our_home)
    return main_home, our_home


def test_what_the_desktop_reports_is_counted_as_main_counts_it(tmp_path: Path) -> None:
    main_home, our_home = both_desktops(tmp_path)
    mains, ours = rows(main_home), rows(our_home)
    assert ours == mains
    assert len(ours) >= 15


# -- packages and the wire -------------------------------------------------------------------------------

_MAIN_PACKAGE = """
import json
from hermes_cli.observability.shared_metrics import SharedMetricsStore
paths = SharedMetricsStore().create_and_export_package()
print(json.dumps([json.loads(p.read_text()) for p in paths]))
"""


def metrics_of(packages: list[dict]) -> list[tuple[str, str, str, int]]:
    return sorted((p["period_start"], m["name"], json.dumps(m["dimensions"], sort_keys=True), m["value"])
                  for p in packages for m in p["metrics"])


def unpackaged(home: Path) -> None:
    """Put a store back to before any package was made (`main` packages at its exit flush): the rows
    unpackaged, no package, no consent marks or windows. The same edit on either tree's store."""
    root = home / "telemetry" / "shared_metrics"
    with closing(sqlite3.connect(root / "metrics.sqlite3")) as conn, conn:
        conn.execute("UPDATE counter_aggregates SET packaged_value = 0")
        for table in ("package_outbox", "consent_marks", "send_consent_windows"):
            conn.execute(f"DELETE FROM {table}")
    for path in (root / "outbox").glob("*.json"):
        path.unlink()


def test_each_side_packages_the_others_store_alike(tmp_path: Path) -> None:
    """The rows `main` wrote, packaged by this build, are `main`'s packages; the rows this build wrote,
    packaged by `main`, are this build's."""
    main_home, our_home = both_desktops(tmp_path)
    mains_own = [json.loads(p.read_text()) for p in (main_home / "telemetry/shared_metrics/outbox").glob("*.json")]
    for source, target in ((main_home, tmp_path / "ours-of-main"), (our_home, tmp_path / "main-of-ours"),
                           (our_home, tmp_path / "ours-of-ours")):
        shutil.copytree(source / "telemetry", target / "telemetry")
        (target / "config.yaml").write_text(ON)
    unpackaged(tmp_path / "ours-of-main")
    ours_of_main = [json.loads(p.read_text()) for p in Store(tmp_path / "ours-of-main").package_now()]
    ours_own = [json.loads(p.read_text()) for p in Store(tmp_path / "ours-of-ours").package_now()]
    main_of_ours = main_python(tmp_path / "main-of-ours", _MAIN_PACKAGE)
    assert metrics_of(ours_of_main) == metrics_of(mains_own)
    assert metrics_of(main_of_ours) == metrics_of(ours_own) == metrics_of(mains_own)
    assert {p["install_id"] for p in ours_of_main} == {rows_id(main_home)}
    for package in (*ours_of_main, *ours_own):
        assert set(package) == set(mains_own[0]) and package["schema_version"] == mains_own[0]["schema_version"]


def rows_id(home: Path) -> str:
    with closing(sqlite3.connect(home / "telemetry" / "shared_metrics" / "metrics.sqlite3")) as conn:
        return conn.execute("SELECT value FROM telemetry_state WHERE key = 'install_id'").fetchone()[0]


_MAIN_SEND = """
import json, sys
from hermes_cli.observability.shared_metrics import SharedMetricsStore
from hermes_cli.observability.shared_metrics_sender import SharedMetricsSender
endpoint = json.load(sys.stdin)
store = SharedMetricsStore()
store.create_and_export_package()
outcome = SharedMetricsSender(store, endpoint, consent_check=None).send_pending()
print(json.dumps(outcome.sent))
"""


def ready_to_send(home: Path) -> None:
    """The same edit on both stores: unpackaged, today's rows moved to yesterday (a whole day), and a
    consent window open from three days ago until now, so that day may be sent."""
    unpackaged(home)
    now = datetime.now(UTC)
    opened = (now - timedelta(days=3)).isoformat().replace("+00:00", "Z")
    with closing(sqlite3.connect(home / "telemetry" / "shared_metrics" / "metrics.sqlite3")) as conn, conn:
        conn.execute("UPDATE counter_aggregates SET period_start = ? WHERE period_start > ?",
                     (_YESTERDAY, _YESTERDAY))
        conn.execute("INSERT INTO send_consent_windows VALUES (?, ?, NULL)",
                     (opened, now.isoformat().replace("+00:00", "Z")))


def test_both_senders_post_the_same_package_to_the_service(tmp_path: Path) -> None:
    main_home, our_home = both_desktops(tmp_path)
    with StandIn({f"POST {PATH}": Reply({"accepted": True}, 202)}) as server:
        endpoint = f"{server.url}{PATH}"
        for home in (main_home, our_home):
            ready_to_send(home)
        assert main_python(main_home, _MAIN_SEND, endpoint) == 1
        store = Store(our_home)
        store.package_now()
        assert Sender(store, endpoint, consented=lambda: True, post=post, sleep=lambda _s: None).run().sent == 1
    main_request, our_request = server.requests

    def comparable(body: bytes) -> dict:
        data = json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)
        for key in ("package_id", "install_id", "generated_at"):
            data.pop(key)
        data["resource"].pop("hermes_version")
        data["metrics"] = sorted(data["metrics"],
                                 key=lambda m: (m["name"], json.dumps(m["dimensions"], sort_keys=True)))
        return data

    assert comparable(our_request.body) == comparable(main_request.body)
    for header in ("content-type", "user-agent", "content-encoding"):
        assert our_request.headers.get(header) == main_request.headers.get(header)
