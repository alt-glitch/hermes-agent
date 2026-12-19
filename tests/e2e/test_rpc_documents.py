"""A file a person attaches that is not a picture reaches the model (desktop-v1's 10:00 report), through the real
server (`python -m hermes.rpc --stdio`) with `tests/e2e/fake_provider.py` as the model.

`main`'s desktop sends such a file as an `@file:` reference the turn expands: its text inlined, a binary one pointed
at on disk (tests/differential/test_rpc_documents_vs_main.py compares the words). Before, the model was sent only the
typed words: the file stayed on the user row for clients and the model answered without knowing it existed."""

import base64
import json
import re
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _put(peer: Any, name: str, mime: str, data: bytes) -> str:
    return peer.call("attachments.put", {"name": name, "mime": mime, "data": base64.b64encode(data).decode()})["id"]


def _sent(log: Path) -> str:
    """The text of the last user message the model was sent."""
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    content = [b for b in bodies if b.get("tools")][-1]["messages"][-1]["content"]
    return content if isinstance(content, str) else "\n".join(p.get("text", "") for p in content)


def test_an_attached_text_file_and_a_pdf_reach_the_model(stdio: Any) -> None:
    peer, log = stdio([{"text": "It says to use pnpm."}])
    peer.call("session.follow", {"session": "d"})
    notes = _put(peer, "notes.txt", "text/plain", b"Use pnpm, not npm.\n")
    report = _put(peer, "report.pdf", "application/pdf", b"%PDF-1.7\n\x00\x01")
    peer.call("turn.send", {"session": "d", "request": "a", "text": "What do these say?", "create": {},
                            "attachments": [notes, report]})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    sent = _sent(log)
    assert sent.startswith("What do these say?\n\n--- Attached Context ---\n\n📄 @file:")
    assert "notes.txt (5 tokens)\n```\nUse pnpm, not npm.\n\n```" in sent
    where = re.search(r"📎 @file:\S*report\.pdf \(application/pdf, 11 B\) — binary file, not inlined as text\. "
                      r"It is available on disk at `([^`]+)`", sent)
    assert where is not None, sent
    assert Path(where.group(1)).read_bytes() == b"%PDF-1.7\n\x00\x01"   # the path the agent's tools are told opens
    user = next(m for m in peer.call("sessions.messages", {"session": "d"})["messages"] if m["role"] == "user")
    shown = json.dumps(user["parts"])
    assert "Attached Context" not in shown and "Use pnpm" not in shown   # clients show the words and the files
    assert [p["name"] for p in user["parts"] if p["kind"] == "attachment"] == ["notes.txt", "report.pdf"]


def test_attached_files_past_half_the_window_refuse_the_turn_in_mains_words(stdio: Any, world: Any) -> None:
    home, _ = world([{"text": "never asked"}])
    (home / "config.yaml").write_text((home / "config.yaml").read_text() + "  context_length: 4000\n")
    peer, log = stdio(None)
    peer.call("session.follow", {"session": "r"})
    files = [_put(peer, f"{n}.txt", "text/plain", b"word " * 900) for n in ("a", "b")]
    peer.call("turn.send", {"session": "r", "request": "a", "text": "Read both.", "create": {}, "attachments": files})
    ended = peer.until("turn.finished", timeout=60)["event"]
    assert ended["outcome"] != "answered"
    refused = r"@ context injection refused: \d+ tokens exceeds the 50% hard limit \(2000\)\."
    assert re.search(refused, json.dumps(ended))
    assert not log.exists()                                        # the model was never asked


def test_a_text_file_sent_with_a_steer_joins_the_running_turn_with_its_text(stdio: Any) -> None:
    peer, log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 1; echo slept"}}]},
                       {"text": "Using pnpm."}])
    peer.call("session.follow", {"session": "s"})
    peer.call("turn.send", {"session": "s", "request": "a", "text": "Install it.", "create": {}})
    peer.until("tool.started")
    notes = _put(peer, "notes.txt", "text/plain", b"Use pnpm, not npm.\n")
    steered = peer.call("turn.send", {"session": "s", "request": "b", "text": "Read this first.", "mode": "steer",
                                      "attachments": [notes]})
    assert steered["status"] == "steered"
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    sent = _sent(log)
    assert "Read this first." in sent
    assert "--- Attached Context ---\n\n📄 @file:" in sent and "notes.txt (5 tokens)\n```\nUse pnpm, not npm.\n" in sent
    assert [e["event"]["request"] for e in peer.events if e["event"]["kind"] == "turn.started"] == ["a"]
