"""Shared metrics against `main`: the same user actions, through `main` (`b.sh`) and through this tree, put
the same rows on the wire to a local stand-in for the Nous ingest service (`tests/e2e/metrics_capture.py`;
no real network).

Each case is one `hermes -z` conversation (and, for the chat path, one `hermes chat -Q -q`) on a profile
that opted in three days ago (its store seeded with
the consent window a consented store records). A package is sent only once its whole
UTC day lies inside a consent window, so the day is closed the only way a test can close it: the store,
whose file and schema `main` and this build share, is aged by one day, and a second `hermes -z` (the
trigger) packages and sends. Both sides then sent the aged day's packages; their rows, summed by metric
and dimensions, must be equal.

What is not compared, and why:
- `resource.hermes_version`: each binary's own version.
- the install snapshot's `behind_bucket`, `release_channel` and `version_age_bucket`: facts about each
  binary's own install (its checkout, branch and commit date), not about the user's actions.
- the buckets that time each binary's own work (`latency_bucket`, `duration_bucket`,
  `active_duration_bucket`, `ttft_bucket`; every other dimension and every count is compared): start-up,
  tool, turn and first-token times, which this build means to beat and which a loaded host moves across a
  bucket edge on either side. Each package still validates against `main`'s schema.
- `main`'s CLI turns run through its local gateway, which records `hermes.startup.latency`
  (`gateway_boot`), `hermes.platform.delivery` and `hermes.gateway.reply_latency` for platform `local`.
  This build's one-shot prints its own reply; the gateway it keeps behind `-z` records nothing yet
  (`notes/plans/telemetry.md`, "No counterpart").
"""

import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import jsonschema
import psutil
import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider, metrics_capture

from hermes.store.metrics import MetricsStore

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

# main's schema (hermes_cli/observability/schemas/ at 770108ef16), committed byte for byte with the contracts.
SCHEMA = Path(__file__).resolve().parents[2] / "contracts/telemetry/hermes.shared_metrics.v4.schema.json"
INSTALL_FACTS = frozenset({"behind_bucket", "release_channel", "version_age_bucket"})
# Dimensions that time each binary's own work (start-up, a tool's run, a turn, a first token), not the
# user's action: a loaded host moves them across a bucket edge on either side.
TIMED = frozenset({"latency_bucket", "duration_bucket", "active_duration_bucket", "ttft_bucket"})
MAIN_GATEWAY_ROWS = {("hermes.startup.latency", "surface", "gateway_boot"),
                     ("hermes.platform.delivery", "platform", "local"),
                     ("hermes.gateway.reply_latency", "platform", "local")}
READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
CASES = {
    "answer": ([{"text": "hello there"}], ""),
    "tool": ([READ, {"text": "read it"}], ""),
    "two_tools": ([{"tool_calls": [READ["tool_calls"][0], {"name": "search_files",
                                                            "arguments": {"pattern": "x"}}]}, {"text": "ok"}], ""),
    "unknown_tool": ([{"tool_calls": [{"name": "no_such_tool", "arguments": {}}]}, {"text": "ok"}], ""),
    "rejected": ([{"status": 400, "error": "bad request: nope"}], ""),
    "cap": ([READ, {"text": "summary"}], "agent:\n  max_turns: 1\n"),
}
# How the user asks: `-z` (the one-shot), and the chat command's single query (`-q`, quiet).
ASKS = {"oneshot": ("-z", "go"), "query": ("chat", "-Q", "-q", "go")}
QUERY_CASES = ("answer", "tool", "two_tools", "unknown_tool")


def _config(port: int, endpoint: str, extra: str) -> str:
    return ("model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{port}/v1\n"
            "telemetry:\n  shared_metrics:\n    enabled: true\n    send: true\n    offer_version: 2\n"
            f"    endpoint: {endpoint}\n{extra}")


def _run(side: str, home: Path, work: Path, steps: list[dict], endpoint: str, extra: str = "",
         ask: tuple[str, ...] = ASKS["oneshot"]) -> str:
    log = home.parent / f"requests-{len(list(home.parent.glob('requests-*')))}.jsonl"
    server = fake_provider.serve(steps, log, "Fake title", measured=True)
    try:
        (home / "config.yaml").write_text(_config(server.server_address[1], endpoint, extra))
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
        argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [
            str(Path(sys.executable).parent / "hermes")]
        proc = subprocess.run([*argv, *ask], env=env, cwd=work, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=300)
    finally:
        server.shutdown()
        server.server_close()
    return proc.stdout


def stop_gateway(home: Path) -> None:
    """The gateway either build keeps behind `-z` (`--idle-exit`), and anything else it started on *home*
    (`main`'s launcher and runtime processes): stopped, and waited for, so their exit writes land before the
    store is aged and no process outlives the test. A gateway still starting has no pid file yet, so the
    processes are found by their `HERMES_HOME`."""
    try:
        pid = json.loads((home / "gateway.pid").read_text())["pid"]
        handle = os.pidfd_open(pid)
    except (OSError, ValueError, KeyError, TypeError):
        handle = None
    if handle is not None:
        try:
            os.kill(pid, signal.SIGTERM)
            select.select([handle], [], [], 30)
        finally:
            os.close(handle)
    started = []
    for process in psutil.process_iter():
        try:
            if process.uids().real == os.getuid() and process.environ().get("HERMES_HOME") == str(home):
                process.terminate()
                started.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    _, alive = psutil.wait_procs(started, timeout=30)
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            continue


def age(database: Path, days: int = 1) -> None:
    """Move every day the store counted, packaged or exported back by *days* (consent windows stay)."""
    shift = timedelta(days=days)

    def back(stamp: str) -> str:
        if len(stamp) == 10:
            return (date.fromisoformat(stamp) - shift).isoformat()
        return (datetime.fromisoformat(stamp) - shift).astimezone(UTC).isoformat().replace("+00:00", "Z")

    db = sqlite3.connect(database)
    with db:
        days = db.execute("SELECT DISTINCT period_start FROM counter_aggregates ORDER BY period_start").fetchall()
        for (day,) in days:
            db.execute("UPDATE counter_aggregates SET period_start = ? WHERE period_start = ?", (back(day), day))
        rows = db.execute("SELECT package_id, period_start, period_end, created_at, exported_at, payload_json"
                          " FROM package_outbox").fetchall()
        for package_id, start, end, created, exported, payload in rows:
            body = json.loads(payload)
            for key in ("period_start", "period_end", "generated_at"):
                body[key] = back(body[key])
            db.execute("UPDATE package_outbox SET period_start = ?, period_end = ?, created_at = ?, exported_at = ?,"
                       " payload_json = ? WHERE package_id = ?",
                       (back(start), back(end), back(created), back(exported) if exported else None,
                        json.dumps(body, sort_keys=True, separators=(",", ":")), package_id))
        db.execute("UPDATE consent_marks SET stamp = ? WHERE name = 'data'",
                   (back(db.execute("SELECT stamp FROM consent_marks WHERE name = 'data'").fetchone()[0]),))
    db.close()


def wire(side: str, root: Path, steps: list[dict], extra: str,
         ask: tuple[str, ...] = ASKS["oneshot"]) -> tuple[Counter, list[dict]]:
    """The aged day's rows *side* sent, summed by (metric, dimensions), and every package it sent."""
    home, work = root / side / "home", root / side / "work"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    (work / "a.txt").write_text("x\n")
    MetricsStore(home).reconcile(True, datetime.now(UTC) - timedelta(days=3))   # opted in three days ago
    capture = metrics_capture.serve()
    try:
        _run(side, home, work, steps, capture.url, extra, ask)
        stop_gateway(home)
        age(home / "telemetry" / "shared_metrics" / "metrics.sqlite3")
        day = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
        _run(side, home, work, [{"text": "trigger"}], capture.url)
        capture.wait_for(1, timeout=15)
        stop_gateway(home)
        sent = [p for p in capture.packages if p["period_start"].startswith(day)]
    finally:
        capture.close()
    rows: Counter = Counter()
    for package in sent:
        for metric in package["metrics"]:
            dims = metric["dimensions"]
            if metric["name"] == "hermes.install.snapshot":
                dims = {k: v for k, v in dims.items() if k not in INSTALL_FACTS}
            dims = {k: v for k, v in dims.items() if k not in TIMED}
            if any(metric["name"] == name and dims.get(key) == value for name, key, value in MAIN_GATEWAY_ROWS):
                continue
            rows[(metric["name"], json.dumps(dims, sort_keys=True))] += metric["value"]
    return rows, sent


@pytest.mark.parametrize(("case", "how"), [*((c, "oneshot") for c in sorted(CASES)),
                                           *((c, "query") for c in QUERY_CASES)])
def test_the_same_actions_send_the_same_rows_as_main(tmp_path: Path, case: str, how: str) -> None:
    steps, extra = CASES[case]
    main_rows, main_sent = wire("main", tmp_path, steps, extra, ASKS[how])
    ours_rows, ours_sent = wire("ours", tmp_path, steps, extra, ASKS[how])
    assert main_sent, "main sent nothing: the comparison would be of two empty sets"
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text()))
    for package in ours_sent:
        validator.validate(package)
        assert sorted(package) == sorted(main_sent[0])
        assert sorted(package["resource"]) == sorted(main_sent[0]["resource"])
    differing = {key: (ours_rows.get(key, 0), main_rows.get(key, 0)) for key in {*ours_rows, *main_rows}
                 if ours_rows.get(key, 0) != main_rows.get(key, 0)}
    listed = "\n".join(f"{key}: {counts}" for key, counts in sorted(differing.items()))
    assert not differing, f"rows (ours, main) that differ:\n{listed}"
