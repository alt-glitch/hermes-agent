"""A reply the agent cannot handle (a broken provider or proxy streaming a malformed tool call) stops the turn with
`main`'s words, not a traceback, and the conversation goes on (harness invariants 4 and 8: an exception after the
round opened must not kill the session). `main` (agent/turn_loop_errors.py, `local_processing_error`) prints "Hermes
hit an internal error while handling the model's reply and stopped this turn. Your message is saved. ..." with the
error's first line as its details and exits 0; `continue` on the same conversation then answers.

Both builds get the same scripted stream through `hermes -z`, then `hermes -z continue --resume <id>`. Compared: the
exit codes, the words before "Details:" (each build names its own error there), and that the second request carries
the first message (it was saved).
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

BROKEN = [{"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "fake-model",
           "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]},
          {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "fake-model",
           "choices": [{"index": 0, "delta": {"tool_calls": [{"index": "zero", "id": "call_1", "type": "function",
                                                              "function": {"name": 5, "arguments": "{}"}}]},
                        "finish_reason": "tool_calls"}]}]


def conversation(side: str, root: Path) -> tuple[list[tuple[int, str]], list[dict]]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve([{"chunks": BROKEN}, {"text": "Back on track."}], log)
    runs = []
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                          "auxiliary:\n  background_review:\n    enabled: false\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
        argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [
            str(Path(sys.executable).parent / "hermes")]
        for extra in ((), ("--resume", "SID")):
            if extra:
                conn = sqlite3.connect(home / "state.db")
                try:
                    [(sid,)] = conn.execute("SELECT id FROM sessions WHERE message_count > 0")
                finally:
                    conn.close()
                extra = ("--resume", sid)
            prompt = "continue" if extra else "Make the change."
            done = subprocess.run([*argv, "-z", prompt, *extra], env=env, cwd=work, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=300)
            runs.append((done.returncode, done.stdout))
    finally:
        server.shutdown()
        server.server_close()
    chats = [r["body"] for r in fake_provider.requests(log)
             if r["path"].endswith("/chat/completions") and r["body"].get("tools")]
    return runs, chats


def test_a_reply_the_agent_cannot_handle_stops_the_turn_in_mains_words_and_the_conversation_goes_on(
        tmp_path: Path) -> None:
    theirs, their_chats = conversation("main", tmp_path)
    ours, our_chats = conversation("ours", tmp_path)
    (their_code, their_out), (their_again, their_answer) = theirs
    (our_code, our_out), (our_again, our_answer) = ours
    assert their_code == 0 and "Details: " in their_out
    assert our_code == their_code and "Traceback" not in our_out
    assert our_out.split("Details: ")[0] == their_out.split("Details: ")[0]
    assert our_out.split("Details: ")[1].strip()                 # this build's own error, named
    assert (our_again, our_answer.strip()) == (their_again, their_answer.strip()) == (0, "Back on track.")
    for chats in (their_chats, our_chats):   # the first message was saved and is sent with `continue`
        roles = [(m["role"], m["content"]) for m in chats[-1]["messages"][1:]]
        assert [r for r, _ in roles] == ["user", "assistant", "user"]
        assert roles[0][1] == "Make the change." and roles[2][1] == "continue"
        assert roles[1][1].startswith("Hermes hit an internal error while handling the model's reply")
