"""A stored chat many windows long, with no reading to anchor an estimate, is compacted before its next turn when the
messaging gateway serves it, and only then (`main`: gateway/run_turn_hygiene.py, session hygiene at 85% of the window
on every turn its gateway runtime admits; its terminal UI and desktop run `run_conversation` directly, where the
agent defers an unanchored estimate to the provider, e9313f6458). Over the real live registry, the real engine and a
real `Session` against the scripted provider, whose window refuses an oversized request as a real one does.

The `-z` half of the same rule is compared with `main` in tests/differential/test_agent_huge_resume_vs_main.py."""

import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from tests.e2e import fake_provider

from hermes.agent import EndReason, Session, SessionOptions, TurnResult
from hermes.core.home import Home
from hermes.rpc import events as ev
from hermes.rpc.live.engine import AgentEngine
from hermes.rpc.live.sessions import Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import Send
from hermes.rpc.types import Epoch, RequestId, SessionId
from hermes.store.admissions import Admissions
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state

WINDOW = 64_000
WAIT = 120.0
ROWS = 600                             # about 1.2 MB: some five windows
KEY = SessionId("20260101_090000_b16c4a")


def _stored(home: Path, key: str, source: str) -> None:
    """One conversation of *ROWS* rows written as `main` writes them: no token counts, no usage anchor."""
    open_state(home).close()
    words = ["release", "notes", "deploy", "sqlite", "window", "summary", "parser", "cache", "branch", "review"]
    now = time.time() - 3600
    conn = sqlite3.connect(home / "state.db")
    with conn:
        conn.execute("INSERT INTO sessions (id, source, model, started_at, message_count) VALUES (?, ?, ?, ?, ?)",
                     (key, source, "fake-model", now, ROWS))
        conn.executemany(
            "INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            [(key, "user" if i % 2 == 0 else "assistant",
              f"{'Question' if i % 2 == 0 else 'Answer'} {i // 2}: " + " ".join(words[(i + k) % 10]
                                                                               for k in range(300)),
              now + i) for i in range(ROWS)])
    conn.close()


def _turns(tmp_path: Path, source: str, texts: list[str], *, aux_step: dict | None = None,
           compression: str = "") -> tuple[list[str], list[dict], Path]:
    """Each of *texts* sent as a turn of the stored chat once the one before finished, through the engine of a
    messaging gateway that serves `telegram` as a platform: the turns' outcomes, the chat requests in order, and
    the home."""
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": "Here is the latest answer."}], log, "## Goal\nAnswer.", measured=True,
                                 prefix_tokens=10_000, window=WINDOW, aux_step=aux_step)
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                      f"  context_length: {WINDOW}\n"
                                      "auxiliary:\n  background_review:\n    enabled: false\n"
                                      "  title_generation:\n    enabled: false\n" + compression)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    _stored(home, KEY, source)
    finished: list[str] = []
    done = threading.Semaphore(0)

    def observe(stream: SessionId | None, _seq: int, event: ev.Event) -> None:
        if stream == KEY and isinstance(event, ev.TurnFinished):
            finished.append(event.outcome)
            done.release()

    state = open_state(home)
    catalog = Catalog(state)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
    engine = AgentEngine(home=Home.at(home), catalog=catalog, environ=environ,
                         platform_of=lambda s: s if s == "telegram" else None)
    live = Live(Streams(Epoch("e"), observer=observe), Admissions(state), engine, epoch=1)
    try:
        for n, text in enumerate(texts, start=1):
            live.send(Send(session=KEY, request=RequestId(f"r{n}"), text=text),
                      lambda session: catalog.get(session) is not None)
            assert done.acquire(timeout=WAIT), f"turn {n} never finished"
    finally:
        live.close()
        live.join(WAIT)
        engine.close()
        state.close()
        server.shutdown()
        server.server_close()
    return finished, [r["body"] for r in fake_provider.requests(log) if r["path"].endswith("/chat/completions")], home


def _kinds(chats: list[dict]) -> list[str]:
    return ["agent" if b.get("tools") else "summary" for b in chats]


@pytest.mark.parametrize(("source", "gateway"), [("telegram", True), ("desktop", False)])
def test_a_huge_stored_chat_is_compacted_before_the_turn_only_where_main_runs_hygiene(
        tmp_path: Path, source: str, gateway: bool) -> None:
    finished, chats, _home = _turns(tmp_path, source, ["And the latest question?"])
    assert finished == ["answered"]
    sizes = [fake_provider.prompt_tokens(b, True, 10_000) for b in chats]
    if gateway:   # compacted first: the oversized history never reaches the provider
        assert _kinds(chats) == ["summary", "agent"] and sizes[1] <= WINDOW
    else:         # the agent's gate waits for a reading: the provider refuses, then it compacts and asks again
        assert _kinds(chats) == ["agent", "summary", "agent"] and sizes[0] > WINDOW >= sizes[2]


def test_a_failed_hygiene_summary_is_not_asked_again_until_its_cooldown_ends(tmp_path: Path) -> None:
    """`main` stores the hygiene failure's cooldown (`compression.hygiene_failure_cooldown_seconds`, 300 s by default;
    #74136: one kept in memory re-ran the failing compaction at every restart) and skips hygiene while it runs."""
    began = time.time()
    finished, chats, home = _turns(tmp_path, "telegram", ["First?", "Second?"],
                                   aux_step={"status": 500, "error": "the summary model is down"},
                                   compression="compression:\n  hygiene_failure_cooldown_seconds: 1000\n")
    # turn 1: hygiene's summary fails; the oversized request is refused; the agent's overflow summary fails too
    # turn 2: no hygiene while the cooldown runs, so the turn's first request is the agent's (refused again,
    # and the provider's refusal is answered by the agent's overflow compaction, which no cooldown holds)
    assert _kinds(chats) == ["summary", "agent", "summary", "agent", "summary"], _kinds(chats)
    assert finished[0] != "answered"
    conn = sqlite3.connect(home / "state.db")
    try:
        [(until,)] = conn.execute("SELECT compression_failure_cooldown_until FROM sessions WHERE id = ?", (KEY,))
    finally:
        conn.close()
    assert began + 1000 <= until <= time.time() + 1000


def test_a_stop_while_hygiene_summarizes_keeps_the_message_and_ends_the_turn_interrupted(tmp_path: Path) -> None:
    """The person stops while hygiene's summary is being written (it runs before their message joins): the turn
    ends interrupted, never as a crash, and the message they sent is stored."""
    home = tmp_path / "home"
    home.mkdir()
    seen, release = threading.Event(), threading.Event()
    server = fake_provider.serve([{"text": "never asked"}], tmp_path / "requests.jsonl", "## Goal\nAnswer.",
                                 measured=True, prefix_tokens=10_000, window=WINDOW, aux_seen=seen, aux_ready=release)
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                      f"  context_length: {WINDOW}\n"
                                      "auxiliary:\n  background_review:\n    enabled: false\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    _stored(home, KEY, "telegram")
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
    outcome: list[TurnResult] = []
    try:
        with Session.resume(Home.at(home), KEY, environ=environ,
                            options=SessionOptions(source="telegram", platform="telegram", hygiene=True)) as session:
            turn = threading.Thread(target=lambda: outcome.append(session.run_turn("Stop me while you summarize.")))
            turn.start()
            try:
                assert seen.wait(WAIT), "hygiene never asked for its summary"
                assert session.interrupt()
            finally:
                release.set()
                turn.join(WAIT)
            stored = session.transcript.messages
    finally:
        server.shutdown()
        server.server_close()
    [result] = outcome
    assert result.reason is EndReason.INTERRUPTED
    assert [r["content"] for r in stored if r["role"] == "user"][-1] == "Stop me while you summarize."
    assert len(stored) >= ROWS + 1                      # nothing was compacted
