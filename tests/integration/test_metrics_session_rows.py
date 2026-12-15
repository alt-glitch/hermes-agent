"""Shared-metrics rows a real `Session` records for work outside a single model or tool call, on the
scripted provider (`tests/e2e/fake_provider.py`) and the real store.

- `hermes.compression.count` (`main`'s `finish_compression_attempt`): `/compress` on a long conversation is
  a manual success; on one with too few messages a skip (`insufficient_messages`); a summarizer that fails
  with a server error and leaves the rows is a failure. Main's trigger, outcome and class vocabulary only.
- `hermes.fallback.count` (`main`'s `record_fallback`): the primary refuses the key, the next route of the
  chain answers: one row with the classified reason and the two providers' public names.
- `hermes.tool_approval.count` (`main`'s `record_approval`): a command put to the user counts how the
  prompt ended (approved, denied, timed out), attributed to its tool call, and that call's
  `hermes.tool_call.count` carries the same `approval_outcome` instead of `not_required`.
- `hermes.tool_recovery.count` and `hermes.tool_unavailable.count` (`main`'s harness and signals modules):
  what the model did after a failed call; a built-in the conversation lacks, never a name Hermes does not ship.
- `hermes.delegation.run.count` (`main`'s `finish_delegation_unit`): one row per `delegate_task` call, once
  its last child reported.
"""

import json
import os
import sqlite3
import threading
from collections import Counter
from pathlib import Path

from tests.differential import routed_provider
from tests.e2e.fake_provider import serve

from hermes.agent import Session, SessionOptions
from hermes.agent.questions import OpenQuestion
from hermes.core import metrics as m
from hermes.core.home import Home
from hermes.store.metrics import Metrics, store_path
from hermes.tools.questions.types import ApprovalReply, NoReply, Outcome, Reply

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


def approve(tmp_path: Path, answer: Reply) -> tuple[Counter, Counter]:
    """One `terminal` call of a command that needs approval, the prompt answered with *answer* (an
    `ApprovalReply`, or a `NoReply`); the approval rows and the call's tool row."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (work / "build").mkdir()
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf build"}}]}, {"text": "done"}]
    server = serve(steps, tmp_path / "requests.jsonl", measured=True)
    asked: list[str] = []

    def ask(pending: OpenQuestion) -> None:
        asked.append(pending.id)
        pending.answer(answer)

    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n" + CONSENT)
        recorder = Metrics(home, RESOURCE)
        with Session.open(Home.at(home), environ=environ(tmp_path, home), cwd=work, ask=ask,
                          options=SessionOptions(metrics=recorder)) as session:
            assert session.run_turn("clean up").text == "done"
        recorder.close()
    finally:
        server.shutdown()
        server.server_close()
    assert asked, "the command was not put to the user"
    return rows(home, "hermes.tool_approval.count"), rows(home, "hermes.tool_call.count")


def test_an_allowed_command_counts_its_approval_on_the_tool_call(tmp_path: Path) -> None:
    approvals, calls = approve(tmp_path, ApprovalReply("once"))
    assert only(approvals) == {"attribution": "tool_call", "outcome": "approved"}
    assert only(calls) == {"approval_outcome": "approved", "outcome": "success", "tool_category": "terminal"}


def test_a_denied_command_counts_a_denial_and_a_blocked_call(tmp_path: Path) -> None:
    approvals, calls = approve(tmp_path, ApprovalReply("deny"))
    assert only(approvals) == {"attribution": "tool_call", "outcome": "denied"}
    assert only(calls)["approval_outcome"] == "denied"


def test_a_prompt_nobody_answered_reads_timed_out(tmp_path: Path) -> None:
    approvals, calls = approve(tmp_path, NoReply(Outcome.TIMED_OUT, "nobody answered"))
    assert only(approvals) == {"attribution": "tool_call", "outcome": "timed_out"}
    assert only(calls)["approval_outcome"] == "timed_out"


def run_script(tmp_path: Path, steps: list[dict], options: dict | None = None) -> Path:
    """One turn of *steps* on a consenting home; the home."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (work / "a.txt").write_text("x\n")
    server = serve(steps, tmp_path / "requests.jsonl", measured=True)
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n" + CONSENT)
        recorder = Metrics(home, RESOURCE)
        with Session.open(Home.at(home), environ=environ(tmp_path, home), cwd=work,
                          options=SessionOptions(metrics=recorder, **(options or {}))) as session:
            session.run_turn("go")
        recorder.close()
    finally:
        server.shutdown()
        server.server_close()
    return home


def read(path: str) -> dict:
    return {"tool_calls": [{"name": "read_file", "arguments": {"path": path}}]}


def test_a_failed_call_retried_with_the_same_tool_is_a_same_tool_success(tmp_path: Path) -> None:
    home = run_script(tmp_path, [read("missing.txt"), read("a.txt"), {"text": "found it"}])
    assert rows(home, "hermes.tool_recovery.count") == Counter({tuple(sorted({
        "model": "custom", "next_outcome": "success", "next_tool": "same", "provider": "custom",
        "tool": "read_file"}.items())): 1})


def test_a_failed_call_followed_by_another_tool_is_a_different_tool(tmp_path: Path) -> None:
    search = {"tool_calls": [{"name": "search_files", "arguments": {"pattern": "x"}}]}
    home = run_script(tmp_path, [read("missing.txt"), search, {"text": "ok"}])
    [dims] = rows(home, "hermes.tool_recovery.count")
    assert (dict(dims)["next_tool"], dict(dims)["tool"]) == ("different", "read_file")


def test_a_failed_call_answered_in_text_is_no_tool_call(tmp_path: Path) -> None:
    home = run_script(tmp_path, [read("missing.txt"), {"text": "it is not there"}])
    [dims] = rows(home, "hermes.tool_recovery.count")
    assert (dict(dims)["next_tool"], dict(dims)["next_outcome"]) == ("none", "no_tool_call")


def test_a_successful_call_counts_no_recovery(tmp_path: Path) -> None:
    home = run_script(tmp_path, [read("a.txt"), {"text": "read it"}])
    assert rows(home, "hermes.tool_recovery.count") == Counter()


def test_a_built_in_tool_this_conversation_lacks_is_unavailable(tmp_path: Path) -> None:
    call = {"tool_calls": [{"name": "terminal", "arguments": {"command": "ls"}}]}
    home = run_script(tmp_path, [call, {"text": "ok"}], {"toolsets": ("file",)})
    assert rows(home, "hermes.tool_unavailable.count") == Counter({tuple(sorted({
        "model": "custom", "provider": "custom", "tool_name": "terminal"}.items())): 1})


def test_a_name_hermes_does_not_ship_is_never_unavailable(tmp_path: Path) -> None:
    call = {"tool_calls": [{"name": "my_private_tool", "arguments": {}}]}
    home = run_script(tmp_path, [call, {"text": "ok"}], {"toolsets": ("file",)})
    assert rows(home, "hermes.tool_unavailable.count") == Counter()


def test_a_background_delegation_counts_one_run_when_its_last_child_ends(tmp_path: Path) -> None:
    delegate = {"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
        {"goal": "Say the word alpha"}, {"goal": "Say the word beta"}]}}]}
    queues = {"": [delegate, {"text": "Dispatched."}],
              "word alpha": [{"text": "alpha"}], "word beta": [{"text": "beta"}]}
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    server = routed_provider.serve(queues, tmp_path / "requests.jsonl")
    landed = threading.Event()
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n" + CONSENT)
        recorder = Metrics(home, RESOURCE)
        with Session.open(Home.at(home), environ=environ(tmp_path, home), cwd=work,
                          options=SessionOptions(metrics=recorder)) as session:
            session.on_completion(lambda _event: landed.set())
            assert session.run_turn("Please delegate.").text == "Dispatched."
            assert landed.wait(120), "the background delegation never finished"
        recorder.close()
    finally:
        server.shutdown()
        server.server_close()
    assert rows(home, "hermes.delegation.run.count") == Counter({tuple(sorted({
        "depth": "1", "mode": "background", "outcome": "success", "subagent_count_bucket": "2"}.items())): 1})


def test_a_delegation_whose_child_fails_is_partial() -> None:
    assert m.DelegationRun.of(("completed", "failed"), 1, False, 2).outcome == "partial"
    assert m.DelegationRun.of(("interrupted", "failed"), 2, True, 2) == m.DelegationRun("2", "background",
                                                                                         "cancelled", "2")
    assert m.DelegationRun.of(("failed",), 5, False, 1).depth == "gte_4"


def test_a_repeated_failing_call_counts_each_loop_guard_signal_once(tmp_path: Path) -> None:
    """`hermes.loop_guard.count` (`main`'s record_guardrail_decision / _record_guard): a warning is
    `repeated_tool_call`, a steer `loop_detected`, each once per turn and detector however often it fires. Seven
    identical failing reads: the exact-failure warnings (2-5) and steers (6, 7), and the identical-call streak's
    notice (3, 4) and steer (5): four rows, each counted once."""
    home = run_script(tmp_path, [read("missing.txt")] * 7 + [{"text": "giving up"}])
    assert rows(home, "hermes.loop_guard.count") == Counter({
        tuple(sorted({"detector": detector, "model": "custom", "provider": "custom", "signal": signal}.items())): 1
        for detector in ("exact_failure", "identical_call_streak")
        for signal in ("repeated_tool_call", "loop_detected")})
