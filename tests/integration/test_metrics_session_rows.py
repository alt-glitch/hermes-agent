"""Shared-metrics rows a real `Session` records for work outside a single model or tool call, on the
scripted provider (`tests/e2e/fake_provider.py`) and the real store.

- `hermes.compression.count` (`main`'s `finish_compression_attempt`): `/compress` on a long conversation is
  a manual success; on one with too few messages a skip (`insufficient_messages`); a summarizer that fails
  with a server error and leaves the rows is a failure. Main's trigger, outcome and class vocabulary only.
- `hermes.fallback.count` (`main`'s `record_fallback`): the primary refuses the key, the next route of the
  chain answers: one row with the classified reason and the two providers' public names.
"""

import json
import os
import sqlite3
from collections import Counter
from pathlib import Path

from tests.e2e.fake_provider import serve

from hermes.agent import Session, SessionOptions
from hermes.core import metrics as m
from hermes.core.home import Home
from hermes.store.metrics import Metrics, store_path

RESOURCE = m.resource("1.0.0", "linux", "x86_64", "git")
CONSENT = "telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n    offer_version: 2\n"


def rows(home: Path, metric: str) -> Counter:
    db = sqlite3.connect(store_path(home))
    try:
        found = db.execute("SELECT dimensions_json, value FROM counter_aggregates WHERE metric_name = ?",
                           (metric,)).fetchall()
    finally:
        db.close()
    return Counter({tuple(sorted(json.loads(dims).items())): value for dims, value in found})


def environ(tmp_path: Path, home: Path) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home), "TZ": "UTC"}


def compress(tmp_path: Path, turns: int, aux_step: dict | None = None) -> Counter:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    for n in range(turns):
        (work / f"f{n}.txt").write_text(f"line {n} of the file\n" * 800)
    steps = [step for n in range(turns) for step in (
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat f{n}.txt"}}]}, {"text": f"reply {n}"})]
    server = serve(steps, tmp_path / "requests.jsonl", "## Goal\nKeep going.", measured=True, prefix_tokens=2_000,
                   aux_step=aux_step)
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n" + CONSENT)
        recorder = Metrics(home, RESOURCE)
        with Session.open(Home.at(home), environ=environ(tmp_path, home), cwd=work,
                          options=SessionOptions(metrics=recorder)) as session:
            for n in range(turns):
                assert session.run_turn(f"read f{n}.txt").text == f"reply {n}"
            session.compact()
        recorder.close()
    finally:
        server.shutdown()
        server.server_close()
    return rows(home, "hermes.compression.count")


def only(found: Counter) -> dict[str, str]:
    assert sum(found.values()) == 1, found
    [dims] = found
    return dict(dims)


def test_a_compress_that_summarizes_is_a_manual_success(tmp_path: Path) -> None:
    dims = only(compress(tmp_path, 4))
    assert (dims["trigger"], dims["outcome"], dims["failure_class"]) == ("manual", "success", "none")
    assert m.Compression.admits(dims)


def test_a_compress_with_too_few_messages_is_a_skip(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    server = serve([{"text": "hello"}], tmp_path / "requests.jsonl", measured=True)
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n" + CONSENT)
        recorder = Metrics(home, RESOURCE)
        with Session.open(Home.at(home), environ=environ(tmp_path, home), cwd=work,
                          options=SessionOptions(metrics=recorder)) as session:
            assert session.run_turn("hi").text == "hello"
            assert session.compact().outcome == "nothing"
        recorder.close()
    finally:
        server.shutdown()
        server.server_close()
    dims = only(rows(home, "hermes.compression.count"))
    assert (dims["trigger"], dims["outcome"], dims["failure_class"]) == ("manual", "skipped", "insufficient_messages")


def test_a_summarizer_server_error_is_a_failed_compression(tmp_path: Path) -> None:
    dims = only(compress(tmp_path, 4, aux_step={"status": 500, "error": "Internal Server Error"}))
    assert (dims["trigger"], dims["outcome"], dims["failure_class"]) == ("manual", "failed", "other")


def test_a_fallback_counts_the_reason_and_both_providers(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    primary = serve([{"status": 401, "error": "invalid api key"}] * 4, tmp_path / "primary.jsonl", measured=True)
    backup = serve([{"text": "from the backup"}], tmp_path / "backup.jsonl", measured=True)
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{primary.server_address[1]}/v1\n"
            "fallback_providers:\n  - provider: custom\n    model: backup-model\n"
            f"    base_url: http://127.0.0.1:{backup.server_address[1]}/v1\n    api_key: sk-backup\n"
            "auxiliary:\n  background_review:\n    enabled: false\n" + CONSENT)
        recorder = Metrics(home, RESOURCE)
        with Session.open(Home.at(home), environ=environ(tmp_path, home), cwd=work,
                          options=SessionOptions(metrics=recorder)) as session:
            assert session.run_turn("hi").text == "from the backup"
        recorder.close()
    finally:
        for server in (primary, backup):
            server.shutdown()
            server.server_close()
    dims = only(rows(home, "hermes.fallback.count"))
    assert dims == {"error_class": "auth", "from_provider": "custom", "to_provider": "custom"}
