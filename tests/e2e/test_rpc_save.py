"""`/save` from the terminal UI or the desktop through the real server, as `main`'s terminal UI saves against its
gateway (ui-tui core.ts `save` + `session.export`): bare `/save` writes JSON to
`<home>/sessions/saved/hermes_session_<id>.json`; a typed filename lands in the conversation's folder; `redact`
masks secrets in the file; a conversation that said nothing has nothing to save. The bytes are proven against
`main`'s renderers in tests/differential/test_slash_save_vs_main.py."""

import json
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

# Built from pieces at run time so no committed line carries a provider-shaped token (push protection scans).
KEY = "sk-" + "proj-" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD"


def _said(peer: Any, line: str, session: str | None) -> str:
    return peer.call("commands.run", {"request": f"r-{line}", "line": line, "session": session})["output"]


def test_save_writes_the_conversation_where_mains_terminal_ui_does(stdio: Any, tmp_path: Path) -> None:
    peer, _log = stdio([{"text": "Noted."}])
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    assert _said(peer, "/save", None) == "no conversation yet"
    peer.call("session.follow", {"session": "tea"})
    peer.call("turn.send", {"session": "tea", "request": "t-1", "text": f"my key is {KEY}",
                            "create": {"source": "tui", "cwd": str(work)}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"

    said = _said(peer, "/save", "tea")
    path = Path(said.removeprefix("conversation saved to: "))
    assert path.parent == home / "sessions" / "saved" and path.name.startswith("hermes_session_")
    assert path.suffix == ".json"
    record = json.loads(path.read_text())
    assert [(m["role"], m["content"]) for m in record["messages"]] == [("user", f"my key is {KEY}"),
                                                                        ("assistant", "Noted.")]

    assert _said(peer, "/save md notes.md", "tea") == f"conversation saved to: {work / 'notes.md'}"
    assert "## Assistant - " in (work / "notes.md").read_text()

    assert _said(peer, "/save html page.html redact", "tea") == f"conversation saved to: {work / 'page.html'}"
    page = (work / "page.html").read_text()
    assert page.startswith("<!DOCTYPE html>") and "Noted." in page and KEY not in page

    # the whole record is redacted, not only the messages (main #90361): a key in the title is masked too
    _said(peer, f"/title deploy with {KEY}", "tea")
    assert _said(peer, "/save json kept.json redact", "tea") == f"conversation saved to: {work / 'kept.json'}"
    kept = json.loads((work / "kept.json").read_text())
    assert KEY not in (work / "kept.json").read_text() and kept["title"] and kept["title"].startswith("deploy with")

    assert _said(peer, "/save yaml", "tea") == ("failed to save: Unknown format 'yaml' — expected one of: json, md, "
                                                "html")


def test_a_json_save_past_the_export_cap_is_refused_as_main_refuses_it(stdio: Any, tmp_path: Path) -> None:
    """`sessions.max_export_messages` caps a JSON snapshot (built in memory) as it caps `hermes sessions export`;
    a transcript is not capped (`main`'s `load_save_snapshot`)."""
    peer, _log = stdio([{"text": "Noted."}])
    with (tmp_path / "home" / "config.yaml").open("a") as config:
        config.write("sessions:\n  max_export_messages: 1\n")
    peer.call("session.follow", {"session": "tea"})
    peer.call("turn.send", {"session": "tea", "request": "t-1", "text": "hello", "create": {"source": "tui"}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    said = _said(peer, "/save json", "tea")
    assert said.startswith("failed to save: Session '") and "has more than 1 exportable messages" in said
    assert _said(peer, "/save md", "tea").startswith("conversation saved to: ")
