"""A turn that ends without an answer leaves the row `main` leaves: one `hermes -z` conversation
per case through `main` and through this tree against the scripted provider, then each side's
stored rows of that conversation (role, content, `display_kind`) compared. The boundary row is what
a reopened session shows where the answer would be; the model is never sent it."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from tests.differential import oneshot

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

REFUSED = {"status": 400, "error": "Invalid request: the model refused the message format"}
CASES = {
    "nothing-ran": [REFUSED],
    "a-tool-ran": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}, REFUSED],
    "overflow": [{"status": 400, "error": "This model's maximum context length is 64000 tokens. However, your "
                                          "messages resulted in 70000 tokens."}],
}


def rows(home: Path) -> list[tuple[str, str, str | None]]:
    with sqlite3.connect(home / "state.db") as db:
        return [(role, str(content), kind) for role, content, kind in db.execute(
            "SELECT role, content, display_kind FROM messages WHERE role != 'tool' ORDER BY id")]


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_failed_turn_stores_what_main_stores(tmp_path: Path, case: str) -> None:
    oneshot.run("main", tmp_path, "say hi", CASES[case], "agent:\n  api_max_retries: 1\n")
    oneshot.run("ours", tmp_path, "say hi", CASES[case], "agent:\n  api_max_retries: 1\n")
    theirs, ours = rows(tmp_path / "main" / "home"), rows(tmp_path / "ours" / "home")
    assert ours == theirs
