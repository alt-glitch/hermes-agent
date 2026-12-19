"""`main` continues a conversation this build stored (the operator's rule: `main` must still open and
continue a home this build wrote). This build writes a conversation with a tool call, as a one-shot
(`hermes -z`) and as a chat at this terminal (the REPL's `Session.open` with `local_chat`); then `main`
runs `hermes -z ... --resume <id>` on that home. `main` must exit 0 and send, as the resumed history, the
same messages it sends when it resumes a one-shot it wrote itself with the same turns, every stored
user, assistant and tool row in order with its content.

A row that names `main`'s gateway route (`chat_id` `local-...`, `session_key`, `origin_json`) without
`main`'s creation receipt (`state_meta` `gateway.local_policy.v1:<id>`) is refused by `main`
(`storage_unavailable`, `gateway/session_authority.py` `authorize` -> `restore_local_session` ->
`local_receipt`); a routeless row under a local surface's label is old local history `main` adopts.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from tests.differential import oneshot
from tests.differential.pty_pair import stop_daemons
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions, local_chat
from hermes.core.home import Home
from hermes.core.ids import new_local_session_id

pytestmark = [requires_main, pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")]

STEPS = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "printf hi"}}]}, {"text": "First answer."},
         {"text": "Second answer."}]
PROMPT, AGAIN = "Run it.", "And now?"


def prepare(root: Path, port: int) -> tuple[Path, Path]:
    home, work = root / "home", root / "work"
    home.mkdir(parents=True)
    work.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    return home, work


def hermes(main: bool, home: Path, work: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
               NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if main else [str(Path(sys.executable).parent / "hermes")]
    return subprocess.run([*argv, *args], env=env, cwd=work, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=300)


def write_terminal_chat(home: Path, work: Path) -> None:
    """A chat at this terminal as the REPL opens one (`hermes.cli.repl.conversation`)."""
    sid = new_local_session_id()
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parent), "HERMES_HOME": str(home)}
    options = local_chat(SessionOptions(source="cli"))
    with Session.open(Home.at(home), environ=environ, cwd=work, options=options, session_id=sid) as session:
        assert session.run_turn(PROMPT).text == "First answer."


def stored(home: Path) -> tuple[str, list[tuple[str, str]]]:
    """The conversation's id and its rows (role, content) as stored."""
    conn = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    try:
        sid = conn.execute("SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()[0]
        rows = conn.execute("SELECT role, content FROM messages WHERE session_id=? ORDER BY id", (sid,)).fetchall()
    finally:
        conn.close()
    return sid, [(role, content or "") for role, content in rows]


def history(log: Path) -> list[dict[str, Any]]:
    """The last turn request's messages after the system prompt (it names each home's paths), tool call
    ids as their order of appearance (the scripted provider numbers them by request)."""
    bodies = [b for line in log.read_text().splitlines() if line and (b := json.loads(line)["body"]).get("tools")]
    ids: dict[str, str] = {}

    def call_id(raw: str) -> str:
        return ids.setdefault(raw, f"call-{len(ids) + 1}")

    out = []
    for message in bodies[-1]["messages"]:
        if message.get("role") == "system":
            continue
        kept: dict[str, Any] = {"role": message["role"], "content": message.get("content") or ""}
        if message.get("tool_calls"):
            kept["tool_calls"] = [{"id": call_id(c["id"]), "name": c["function"]["name"],
                                   "arguments": json.loads(c["function"]["arguments"])}
                                  for c in message["tool_calls"]]
        if message.get("tool_call_id"):
            kept["tool_call_id"] = call_id(message["tool_call_id"])
        out.append(kept)
    return out


def write_and_resume(root: Path, writer: str) -> dict[str, Any]:
    """*writer* ("main", "oneshot" or "terminal") stores the first turn; `main` resumes it with `-z`."""
    log = root / "requests.jsonl"
    server = fake_provider.serve([dict(step) for step in STEPS], log, "Fake title", measured=True)
    try:
        home, work = prepare(root, server.server_address[1])
        if writer == "terminal":
            write_terminal_chat(home, work)
        else:
            first = hermes(writer == "main", home, work, "-z", PROMPT)
            assert (first.returncode, first.stdout) == (0, "First answer.\n"), first.stderr
        sid, rows = stored(home)
        resumed = hermes(True, home, work, "-z", AGAIN, "--resume", sid)
    finally:
        server.shutdown()
        server.server_close()
        stop_daemons(root)
    result = {"writer": writer, "session_id": sid, "stored": rows, "exit": resumed.returncode,
              "stdout": resumed.stdout, "stderr": resumed.stderr[-2000:], "history": history(log)}
    (root / "result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    return result


@pytest.fixture(scope="module")
def own(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """`main` resuming a one-shot it wrote itself: the history it sends for these turns."""
    return write_and_resume(tmp_path_factory.mktemp("main-resumes-its-own"), "main")


@pytest.mark.parametrize("writer", ["oneshot", "terminal"])
def test_main_continues_a_conversation_this_build_stored(tmp_path: Path, writer: str, own: dict[str, Any]) -> None:
    assert own["exit"] == 0, own["stderr"]
    ours = write_and_resume(tmp_path, writer)
    assert ours["exit"] == 0, f"main refused to resume our {writer} session: {ours['stderr']}"
    assert ours["stdout"] == "Second answer.\n"
    assert [m["role"] for m in ours["history"]] == ["user", "assistant", "tool", "assistant", "user"]
    assert ours["history"] == own["history"]
    # every row this build stored, in order, with its content, then the new words
    assert [(m["role"], m["content"]) for m in ours["history"]] == [*ours["stored"], ("user", AGAIN)]


def test_a_custom_chat_resumes_after_its_endpoint_moved_as_main_does(tmp_path: Path) -> None:
    """main's chat with a custom endpoint, the endpoint then moved in config.yaml: main resumes it, and so does
    this build, with the same history (both from copies of the same home). The destination differs: main
    resumes on the launch policy it froze with the chat (its first address and that address's credential);
    this build keeps no frozen credential, so it never sends the current key to an address read from history
    and resumes on the configured endpoint."""
    log = tmp_path / "original.jsonl"
    server = fake_provider.serve([{"text": "Initial."}, {"text": "Resumed."}], log)
    moved = fake_provider.serve([{"text": "Resumed."}], tmp_path / "moved.jsonl")
    try:
        home, work = prepare(tmp_path, server.server_port)
        first = hermes(True, home, work, "-z", "One")
        assert (first.returncode, first.stdout) == (0, "Initial.\n"), first.stderr
        stop_daemons(tmp_path)
        sid, rows = stored(home)
        original = (home / "config.yaml").read_text()
        homes = {side: tmp_path / f"home-{side}" for side in ("main", "ours")}
        for copy in homes.values():
            shutil.copytree(home, copy, symlinks=True)
            (copy / "config.yaml").write_text(original.replace(str(server.server_port), str(moved.server_port)))
        theirs = hermes(True, homes["main"], work, "chat", "-Q", "-q", "Two", "--resume", sid)
        assert (theirs.returncode, theirs.stdout) == (0, "Resumed.\n"), theirs.stderr
        main_sent = [m["content"] for m in history(log) if m["role"] == "user"]
        ours = hermes(False, homes["ours"], work, "chat", "-Q", "-q", "Two", "--resume", sid)
        assert (ours.returncode, ours.stdout) == (theirs.returncode, theirs.stdout), ours.stderr
        ours_sent = [m["content"] for m in history(tmp_path / "moved.jsonl") if m["role"] == "user"]
        assert ours_sent == main_sent == ["One", "Two"]
        turns = [line for line in log.read_text().splitlines() if line and json.loads(line)["body"].get("tools")]
        assert len(turns) == 2   # main's two turns; this build sent nothing to the old address
        assert stored(homes["ours"])[1][:len(rows)] == rows
    finally:
        for peer in (moved, server):
            peer.shutdown()
            peer.server_close()
        stop_daemons(tmp_path)
