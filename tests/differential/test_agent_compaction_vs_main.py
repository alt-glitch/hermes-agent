"""Automatic compaction sends `main`'s requests. One long scripted conversation (each turn reads a
~23 KB file with `terminal`, window 64,000) runs through `main` (`hermes chat -q`, one process per
turn, `--resume` after the first) and through `Session` (opened, then resumed per turn), and every
chat request is compared: the same count, the same messages, the summarizer's request whole.

Normalized: session ids (`main`'s `local-<hash>`, ours `YYYYmmdd_HHMMSS_xxxxxx`), the archive
files' timestamps, dates, and the home and work paths. The system prompt and tools[] of the
agent's own requests are compared within each side only (each side repeats its first request's
bytes through every compaction): `main`'s `chat -q` surface and the session's differ in ways
that belong to the prompt-surface slice, not to compaction. For the same reason the scripted
provider counts that prefix as a fixed number of tokens on both sides.

Cases: the first compaction (10 turns, during turn 8), a second one that updates the first summary
(15 turns, during turn 14), a summarizer that replies empty (abort, a 30 s cooldown that holds
compaction through the next turn), and the provider refusing turn 5's last call as over its window
(the compaction that answers it, then the same call again).
"""
from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

SUMMARY = "## Active Task\nKeep reading files.\n\n## Goal\nRead every file."
# `main`'s system row and tools[] measure 10,635 tokens; counted so for both sides, the provider
# reports the same usage for the same conversation and the triggers fire where `main`'s did.
PREFIX_TOKENS = 10_635
WORDS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]


# The provider refusing a request as over its window: the compaction that answers it, then the same
# request again (the ladder's COMPRESS step, the agent's).
OVERFLOW = {"status": 400, "error": "This model's maximum context length is 64000 tokens. However, your messages "
                                    "resulted in 70000 tokens."}


def converse(side: str, root: Path, turns: int, summary: str, overflow_at: int = 0) -> list[dict]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    rng = random.Random(7)
    for i in range(1, turns + 1):
        (work / f"f{i}.txt").write_text("\n".join(" ".join(rng.choice(WORDS) for _ in range(12)) for _ in range(300))
                                        + "\n")
    steps = [step for i in range(1, turns + 1) for step in (
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat f{i}.txt"}}]},
        *([OVERFLOW] if i == overflow_at else []),
        {"text": f"Turn {i}: the file f{i}.txt holds 140 lines of NATO words."})]
    server = fake_provider.serve(steps, log, summary, measured=True, prefix_tokens=PREFIX_TOKENS)
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                          "  context_length: 64000\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
        session_id = ""
        for i in range(1, turns + 1):
            prompt = f"Turn {i}: read f{i}.txt and tell me what you see."
            if side == "main":
                argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat", *(["--resume", session_id] if session_id
                                                                         else []), "-q", prompt]
                subprocess.run(argv, env=env, cwd=work, capture_output=True, text=True, timeout=600,
                               stdin=subprocess.DEVNULL, check=True)
                session_id = session_id or sqlite3.connect(home / "state.db").execute(
                    "SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()[0]
            else:
                options = SessionOptions(source="cli", platform="cli")
                session = (Session.resume(Home.at(home), session_id, environ=env, options=options) if session_id
                           else Session.open(Home.at(home), environ=env, cwd=work, options=options))
                with session:
                    session.run_turn(prompt)
                    session_id = session.id
    finally:
        server.shutdown()
        server.server_close()
    return normalized(log, home, work)


def normalized(log: Path, home: Path, work: Path) -> list[dict]:
    shown = "~/" + home.resolve().relative_to(Path.home()).as_posix() if home.resolve().is_relative_to(Path.home()) \
        else str(home)

    def clean(text: str) -> str:
        # The anchor index quotes archive paths without their leading `~/` (or `/`, outside the user's home).
        for raw, token in ((shown, "$HOME"), (str(home.resolve()), "$HOME"), (str(home), "$HOME"),
                           (shown.removeprefix("~/"), "$HOME"), (str(home.resolve()).lstrip("/"), "$HOME"),
                           (str(work.resolve()), "$WORK"), (str(work), "$WORK")):
            text = text.replace(raw, token)
        text = re.sub(r"local-[0-9a-f]{64}|\d{8}_\d{6}_[0-9a-f]{6}", "$SID", text)
        return re.sub(r"\d{4}-\d{2}-\d{2}", "$DATE", re.sub(r"\d{8}T\d{6}Z", "$STAMP", text))

    def tree(node: object) -> object:
        if isinstance(node, str):
            return clean(node)
        if isinstance(node, list):
            return [tree(item) for item in node]
        if isinstance(node, dict):
            return {key: tree(value) for key, value in node.items()}
        return node

    records = [json.loads(line) for line in log.read_text().split("\n") if line]
    return [tree(r["body"]) for r in records if r["path"].endswith("/chat/completions")]  # type: ignore[misc]


def comparable(bodies: list[dict]) -> list[dict]:
    """The agent's requests without their system row and tools[], after checking that both stay the
    bytes of the first request; the summarizer's requests whole."""
    agent = [b for b in bodies if b.get("tools")]
    assert all(b["tools"] == agent[0]["tools"] and b["messages"][0] == agent[0]["messages"][0] for b in agent)
    return [{**b, "tools": None, "messages": b["messages"][1:]} if b.get("tools") else b for b in bodies]


@pytest.mark.parametrize(("turns", "summary", "summarizer_calls", "overflow_at"), [
    pytest.param(10, SUMMARY, 1, 0, id="first-compaction"),
    pytest.param(15, SUMMARY, 2, 0, id="second-compaction"),
    pytest.param(9, "", 1, 0, id="empty-summary"),
    pytest.param(6, SUMMARY, 1, 5, id="overflow"),
])
def test_compaction_sends_mains_requests(tmp_path: Path, turns: int, summary: str, summarizer_calls: int,
                                         overflow_at: int) -> None:
    theirs = comparable(converse("main", tmp_path, turns, summary, overflow_at))
    ours = comparable(converse("ours", tmp_path, turns, summary, overflow_at))
    assert sum(1 for b in theirs if "tools" not in b) == summarizer_calls
    assert len(ours) == len(theirs)
    for n, (mine, main) in enumerate(zip(ours, theirs, strict=True), start=1):
        assert mine == main, f"request {n} differs"
