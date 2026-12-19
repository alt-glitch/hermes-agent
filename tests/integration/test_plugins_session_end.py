"""Plugin `session.end` means the conversation ended, as `main`'s `on_session_finalize` did (google-meet leaves its
call on it): through the real RPC server (`python -m hermes.rpc --stdio`) with a real plugin in the profile and a
scripted model.

The server keeps eight idle conversations open and puts the rest away from memory; those conversations go on, so
their plugins hear nothing. Deleting a conversation tells them once (`deleted`), whether or not the server still
had it open, and stopping the server tells every open conversation that has a message (`closed`). A `-z` one-shot
ends its conversation with its process.
"""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer

MANIFEST = """\
[plugin]
id = "watcher"
name = "Watcher"
version = "1.0.0"
api = 1

[[hook]]
event = "session.end"
handler = "hooks:ended"
"""

CODE = """\
import json


def ended(event, plugin) -> None:
    with (plugin.data_dir / "ended.jsonl").open("a") as log:
        log.write(json.dumps([event.session_id, event.reason]) + "\\n")
"""
CHATS = 11  # three more than the server keeps open


def heard(home: Path) -> list[list[str]]:
    log = home / "plugin-data" / "watcher" / "ended.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def profile(tmp_path: Path, replies: int) -> tuple[Path, dict[str, str], object]:
    home = tmp_path / "home"
    plugin = home / "plugins" / "watcher"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST)
    (plugin / "hooks.py").write_text(CODE)
    server = fake_provider.serve([{"text": "Noted."}] * replies, tmp_path / "requests.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [watcher]\nmodel:\n  provider: custom\n  default: m\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", TZ="UTC")
    return home, env, server


def test_only_a_real_end_tells_plugins(tmp_path: Path) -> None:
    home, env, model = profile(tmp_path, CHATS)
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        for i in range(CHATS):
            peer.call("session.follow", {"session": f"chat-{i}"})
            peer.call("turn.send", {"session": f"chat-{i}", "request": f"r{i}", "text": "Remember this.",
                                    "create": {"source": "desktop"}})
            assert peer.until("turn.finished")["event"]["outcome"] == "answered"
        assert heard(home) == []  # three conversations were put away from memory; none ended
        assert peer.call("sessions.delete", {"session": "chat-0"})["deleted"] is True   # put away
        assert peer.call("sessions.delete", {"session": "chat-10"})["deleted"] is True  # still open
    finally:
        stdin.close()
        proc.wait(timeout=30)
        model.shutdown()
        model.server_close()
    # Delivered in order once the server has stopped (an open conversation's plugins hear it on their queue):
    # nothing for the three put away, then the deletes, then `closed` for the seven still open.
    events = heard(home)
    assert events[:2] == [["chat-0", "deleted"], ["chat-10", "deleted"]]
    assert sorted(events[2:]) == sorted([f"chat-{i}", "closed"] for i in range(CHATS - 8, CHATS - 1))


def test_a_one_shot_ends_its_conversation(tmp_path: Path) -> None:
    home, env, model = profile(tmp_path, 1)
    try:
        done = subprocess.run([str(Path(sys.executable).with_name("hermes")), "-z", "Hi."], env=env, cwd=tmp_path,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False)
    finally:
        model.shutdown()
        model.server_close()
    assert done.returncode == 0, done.stderr
    assert [reason for _id, reason in heard(home)] == ["closed"]


def test_deleting_from_the_command_line_tells_the_plugins_once(tmp_path: Path) -> None:
    """`hermes sessions delete` in a profile with plugins (every one of the operator's homes has some) deletes and
    tells them the conversation ended, as the RPC server's delete does; it used to refuse as "not in this build"."""
    home, env, model = profile(tmp_path, 2)
    hermes = str(Path(sys.executable).with_name("hermes"))

    def run(*argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([hermes, *argv], env=env, cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=120, check=False)

    try:
        for _ in range(2):
            assert run("-z", "Hi.").returncode == 0
    finally:
        model.shutdown()
        model.server_close()
    ended = heard(home)
    first, second = (sid for sid, _reason in ended)
    done = run("sessions", "delete", first, "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == f"Deleted session '{first}'."
    assert heard(home)[len(ended):] == [[first, "deleted"]]
    with closing(sqlite3.connect(home / "state.db")) as db:
        assert {row[0] for row in db.execute("SELECT id FROM sessions")} == {second}


def test_pruning_tells_the_plugins_and_archiving_tells_them_nothing(tmp_path: Path) -> None:
    """`hermes sessions prune` and `archive` in a profile with plugins (both refused as "not in this build"
    before): a prune deletes and each removed conversation's plugins hear `deleted`, as main fires
    `on_session_delete`; an archive hides an ended conversation and says nothing (it ended before, and the SDK's
    `session.end` has no archive reason: REASONS)."""
    home, env, model = profile(tmp_path, 3)
    hermes = str(Path(sys.executable).with_name("hermes"))

    def run(*argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([hermes, *argv], env=env, cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=120, check=False)

    try:
        for _ in range(3):
            assert run("-z", "Hi.").returncode == 0
    finally:
        model.shutdown()
        model.server_close()
    ended = heard(home)
    first, second, third = (sid for sid, _reason in ended)
    with closing(sqlite3.connect(home / "state.db")) as db, db:
        db.execute("UPDATE sessions SET title = 'old notes' WHERE id = ?", (third,))
        db.execute("UPDATE sessions SET title = 'hide me' WHERE id = ?", (second,))
        db.execute("UPDATE sessions SET ended_at = started_at + 1, end_reason = 'cli_close'")   # what prune takes
    archived = run("sessions", "archive", "--title", "hide me", "--yes")
    assert archived.returncode == 0, archived.stdout + archived.stderr
    assert archived.stdout.startswith("Archived 1 session(s).")
    assert heard(home) == ended
    pruned = run("sessions", "prune", "--title", "old notes", "--yes")
    assert pruned.returncode == 0, pruned.stdout + pruned.stderr
    with closing(sqlite3.connect(home / "state.db")) as db:
        left = {row[0] for row in db.execute("SELECT id FROM sessions")}
    assert left == {first, second}, pruned.stdout
    assert heard(home)[len(ended):] == [[third, "deleted"]]
