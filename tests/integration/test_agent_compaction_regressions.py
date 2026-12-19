"""Compaction against bugs `main` fixed: each test is the behaviour one of `main`'s fix commits
restored, run on real rows (`compaction.compact` on rows read as the store reads them, archives
written under a real home) or through a real `Session` against the scripted provider.

- fb86bc708d: a call's arguments are redacted whole before the summarizer's cut; cut first, a key
  whose end falls past the cut is never recognised and its body reaches the summary.
- bf0b9fef9b: a summarizer that answers with a server error (5xx) aborts the compaction and leaves
  the conversation as it was, instead of replacing the older rows with a fallback summary.
- ca83da535c: a reply written over several rows (text, a tool round, more text) stays whole in the
  tail when the walk would cut between its text rows.
- b80068d42d: each summary lists only the archives its own compaction made: an earlier summary's
  list is not re-listed, so the list does not grow with every compaction.
- d922b62d28: the summarizer reads the original tool results, not the stubs the prune made of them.
"""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from tests.e2e.fake_provider import serve

from hermes.agent import Session
from hermes.agent.compaction import CompactionPolicy, Outcome, Place, Result, compact
from hermes.agent.compaction.row_kinds import Entry, read
from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.ids import SessionId

POLICY = CompactionPolicy.from_config(Config({"model": {"context_length": 64_000}}))
SUMMARY = "## Goal\nKeep going."


def call(call_id: str, name: str, arguments: dict) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def turn(i: int, chars: int) -> list[dict]:
    """A request, a `terminal` read of about *chars* characters, and a long answer."""
    output = (f"line {i} " * 10 + "\n") * (chars // 70)
    return [{"role": "user", "content": f"Turn {i}: read f{i}.txt"},
            {"role": "assistant", "content": "",
             "tool_calls": [call(f"c{i}", "terminal", {"command": f"cat f{i}.txt"})]},
            {"role": "tool", "tool_call_id": f"c{i}",
             "content": json.dumps({"output": output, "exit_code": 0, "error": None})},
            {"role": "assistant", "content": f"Turn {i}: done. " + "Explained at length. " * 150}]


def compacted(home: Path, rows: list[Entry], sent: list[list[dict]]) -> Result:
    """*rows* compacted under a 64,000-token window; each summarizer request lands in *sent*."""
    def summarize(messages: tuple[dict, ...]) -> str:
        sent.append([dict(m) for m in messages])
        return SUMMARY

    return compact(rows, POLICY, Place(home, "~/h", SessionId("sid-rows"), "2026-01-02"), summarize)


def test_a_key_in_a_long_call_never_reaches_the_summarizer(tmp_path: Path) -> None:
    pem = "-----BEGIN RSA PRIVATE KEY-----\n{}\n-----END RSA PRIVATE KEY-----"
    keys = {"a": pem.format("K" * 3_200), "b": pem.format("L" * 6_500)}
    rows = [*turn(0, 200), {"role": "user", "content": "Save the keys."},
            {"role": "assistant", "content": "", "tool_calls": [call("k1", "write_file", keys)]},
            {"role": "tool", "tool_call_id": "k1", "content": json.dumps({"bytes_written": 9_800})},
            {"role": "assistant", "content": "Saved."}, *(row for i in range(1, 13) for row in turn(i, 8_000))]
    sent: list[list[dict]] = []
    result = compacted(tmp_path, read(rows), sent)
    request = json.dumps(sent)
    assert result.outcome is Outcome.COMPACTED and "write_file" in request  # the call was summarized
    for leaked in ("KKKK", "LLLL", "BEGIN RSA"):
        assert leaked not in request, f"{leaked!r} reached the summarizer"


@contextmanager
def failing_summaries(tmp_path: Path, steps: list[dict]) -> Iterator[tuple[Home, dict[str, str]]]:
    """A home on the scripted provider, whose every request without tools (a summary) gets a 500."""
    home_dir, log = tmp_path / "home", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    server = serve(steps, log, measured=True, prefix_tokens=2_000,
                   aux_step={"status": 500, "error": "Internal Server Error"})
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n")
        yield Home.at(home_dir), {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path),
                                  "HERMES_HOME": str(home_dir), "TZ": "UTC"}
    finally:
        server.shutdown()
        server.server_close()


def test_a_summarizer_server_error_leaves_the_conversation_as_it_was(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    for n in range(4):
        (work / f"f{n}.txt").write_text(f"line {n} of the file\n" * 800)
    steps = [step for n in range(4) for step in (
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat f{n}.txt"}}]}, {"text": f"reply {n}"})]
    with failing_summaries(tmp_path, steps) as (home, environ):
        with Session.open(home, environ=environ, cwd=work) as session:
            for n in range(4):
                assert session.run_turn(f"read f{n}.txt").text == f"reply {n}"
            before = list(session.transcript.messages)
            report = session.compact()
            after, session_id = list(session.transcript.messages), session.id
        with Session.resume(home, session_id, environ=environ) as again:
            stored = list(again.transcript.messages)
    assert report.outcome == "aborted", report
    assert after == before and stored == before


def test_every_text_row_of_the_last_reply_stays_verbatim(tmp_path: Path) -> None:
    """The final text row and the next request fill the tail's soft ceiling to within a few tokens,
    so the walk stops between the reply's two text rows; the reply's first text row comes back."""
    following = {"role": "user", "content": "Next question."}

    def final(words: int) -> dict:
        return {"role": "assistant", "content": "PART 2 FINAL REPLY " + "words " * words}

    words = 0
    while POLICY.price(final(words + 1)) + POLICY.price(following) <= POLICY.soft_ceiling:
        words += 1
    rows = [*turn(0, 200), *(row for i in range(1, 11) for row in turn(i, 8_000)),
            {"role": "user", "content": "Explain and check."},
            {"role": "assistant", "content": "PART 1 LEADING REPLY",
             "tool_calls": [call("r1", "terminal", {"command": "true"})]},
            {"role": "tool", "tool_call_id": "r1", "content": "ok1"},
            {"role": "assistant", "content": "", "tool_calls": [call("r2", "terminal", {"command": "cat big"})]},
            {"role": "tool", "tool_call_id": "r2", "content": json.dumps({"output": "x " * 2_000, "exit_code": 0})},
            final(words), following]
    result = compacted(tmp_path, read(rows), [])
    kept = [str(row.content) for row in result.rows]
    assert result.outcome is Outcome.COMPACTED
    assert any("PART 2 FINAL REPLY" in text for text in kept)
    assert any("PART 1 LEADING REPLY" in text for text in kept), "the reply's first text row was summarized"


def test_each_summary_lists_only_its_own_archives(tmp_path: Path) -> None:
    rows = read([*turn(0, 200), *(row for i in range(1, 15) for row in turn(i, 8_000))])
    previous: set[str] = set()
    for batch in range(1, 4):
        result = compacted(tmp_path, rows, [])
        summary = result.rows[result.carrier].summary
        assert result.outcome is Outcome.COMPACTED and summary is not None
        listed = set(summary.archives)
        assert listed and not listed & previous, f"compaction {batch} re-listed {sorted(listed & previous)[:3]}"
        previous = listed
        rows = [*result.rows, *read([row for i in range(14) for row in turn(100 * batch + i, 8_000)])]


def test_the_summarizer_reads_the_original_tool_results(tmp_path: Path) -> None:
    rows = [*turn(0, 200), *(row for i in range(1, 15) for row in turn(i, 8_000))]
    old = json.loads(rows[6]["content"])  # turn 1's result: outside the tail, so the prune stubs it
    old["output"] = old["output"].replace("line 1 ", "line 1 CANARY-7Q3 ", 1)
    rows[6]["content"] = json.dumps(old)
    sent: list[list[dict]] = []
    result = compacted(tmp_path, read(rows), sent)
    assert result.outcome is Outcome.COMPACTED and len(sent) == 1
    assert "CANARY-7Q3" in json.dumps(sent), "the summarizer read the stub, not the result"


def test_a_compacted_conversation_counts_the_messages_it_now_holds(tmp_path: Path) -> None:
    """main sets a session's counters to its active history after a rewrite (_SET_COUNTERS_SQL: `kept + inserted`
    rows and their calls): a session list shows what the conversation now holds. slash's /save comparison found
    main's 10 against the rewrite's 22 (every row ever written)."""
    work = tmp_path / "work"
    work.mkdir()
    for n in range(4):
        (work / f"f{n}.txt").write_text(f"line {n} of the file\n" * 800)
    steps = [step for n in range(4) for step in (
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat f{n}.txt"}}]}, {"text": f"reply {n}"})]
    home_dir, log = tmp_path / "home", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    server = serve(steps, log, measured=True, prefix_tokens=2_000)
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  background_review:\n    enabled: false\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
                   "TZ": "UTC"}
        with Session.open(Home.at(home_dir), environ=environ, cwd=work) as session:
            for n in range(4):
                session.run_turn(f"read f{n}.txt")
            assert session.compact().outcome == "compacted"
            session_id = session.id
    finally:
        server.shutdown()
        server.server_close()
    with sqlite3.connect(home_dir / "state.db") as db:
        counted = db.execute("SELECT message_count, tool_call_count FROM sessions WHERE id = ?",
                             (session_id,)).fetchone()
        active = db.execute("SELECT COUNT(*), COALESCE(SUM(CASE WHEN json_valid(tool_calls) THEN"
                            " json_array_length(tool_calls) ELSE 0 END), 0) FROM messages"
                            " WHERE session_id = ? AND active = 1", (session_id,)).fetchone()
        written = db.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
    assert counted == active and written > active[0]


def test_reasoning_an_old_reply_wrote_inline_never_reaches_the_summarizer(tmp_path: Path) -> None:
    """main strips an assistant row with strip_think_blocks before the summarizer reads it (context_compressor.py):
    any reasoning tag in any case, a block left open at the end, one whose opening tag has attributes (main drops
    the reply's rest with it). The rewrite's own pattern took closed pairs of bare tags only."""
    thought = ["<thinking budget='low'>SECRET-A</thinking>Answer A.", "<THINK>SECRET-B</THINK>Answer B.",
               "Answer C.\n<think>SECRET-C never closed"]
    rows = [*turn(0, 200), *({"role": role, "content": text} for said in thought
                             for role, text in (("user", "Next."), ("assistant", said))),
            *(row for i in range(1, 13) for row in turn(i, 8_000))]
    sent: list[list[dict]] = []
    assert compacted(tmp_path, read(rows), sent).outcome is Outcome.COMPACTED
    request = json.dumps(sent)
    assert "Answer B." in request and "Answer C." in request
    assert not [secret for secret in ("SECRET-A", "SECRET-B", "SECRET-C") if secret in request]
