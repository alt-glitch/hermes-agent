"""Typed approval answers in a Telegram chat, against `main`'s gateway.

`main` (`gateway/slash_commands.py` `_handle_approve_command` / `_handle_deny_command`): `/approve` answers the
oldest open approval and replies with its confirmation ("✅ Command approved. The agent is resuming...", the
session and always forms, plural with `all`); `/deny <reason>` denies and relays the reason to the agent ("❌
Command denied. Reason relayed to the agent: ..."), which reads it in the refused tool result. Each side is its
real gateway with the Telegram stand-in and the fake model (`test_slash_gateway_vs_main.py`'s harness); the model
asks for a recursive delete of a scratch folder, which both gates hold for a person.
"""

import json
from pathlib import Path

import pytest
from main_tree import requires_main
from test_gateway_pause_vs_main import SEEN
from test_slash_gateway_vs_main import started

pytestmark = [requires_main, pytest.mark.platforms("posix")]


def _script(junk: Path) -> list[dict[str, object]]:
    def delete(name: str) -> dict[str, object]:
        return {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {junk / name}"}}]}
    return [delete("one"), {"text": "Removed."}, delete("two"), {"text": "Not removed."}]


def _side(root: Path, main: bool) -> tuple[list[tuple[str, list[str]]], list[str], bool, bool]:
    base = root / ("main" if main else "new")
    junk = base / "junk"
    for name in ("one", "two"):
        (junk / name).mkdir(parents=True)
    with started(base) as start:
        chat = start(main, _script(junk), SEEN, environ={"HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS": "0"})
        shown: list[tuple[str, list[str]]] = []
        for asked, answer in (("clean up", "/approve"), ("tidy again", "/deny not now")):
            chat.say(asked)                                   # the approval card (the turn waits on it)
            shown.append((answer, chat.say(answer, answers=2)))   # the confirmation, then the agent's reply
            chat.idle()
        bodies = [json.loads(line)["body"] for line in chat.log.read_text().splitlines()]
        results = [str(json.loads(m["content"]).get("error") or "")
                   for body in bodies for m in body.get("messages", []) if m["role"] == "tool"]
        return shown, results, (junk / "one").exists(), (junk / "two").exists()


def test_typed_answers_confirm_and_relay_as_mains(tmp_path_factory: pytest.TempPathFactory) -> None:
    root = tmp_path_factory.mktemp("approve-typed")
    theirs, ours = _side(root, True), _side(root, False)
    assert ours[0] == theirs[0]
    assert theirs[0][0][1] == ["✅ Command approved. The agent is resuming...", "Removed."]
    assert theirs[2:] == ours[2:] == (False, True)   # the approved delete ran, the denied one did not
    relayed = 'Reason given by the user: "not now".'
    assert any(relayed in result for result in theirs[1]) and any(relayed in result for result in ours[1])
