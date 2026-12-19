"""A platform's `gateway.platforms.<platform>.skip_context_files`, against `main`'s gateway.

`main` lets a messaging platform skip the project context files of a conversation's working folder
(gateway/session_execution.py `_skip_context_files`, 003b4c8893: AGENTS.md and the like are not read into the
system prompt). Each side is its real gateway process on the Telegram stand-in (the harness of
`test_slash_gateway_vs_main.py`), its chat working in a folder holding an AGENTS.md, its profile holding a
SOUL.md; the first turn's system prompt is read for both, with the switch on and off.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_slash_gateway_vs_main import started

pytestmark = [requires_main, pytest.mark.platforms("posix")]

PROJECT = "Project rule MARKER-AGENTS-7731: answer in haiku."
SOUL = "You are Quill, MARKER-SOUL-4417."


def _system(log: Path) -> str:
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    first = next(body for body in bodies if body.get("tools"))
    return next(m["content"] for m in first["messages"] if m["role"] == "system")


@pytest.fixture(scope="module")
def prompts(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[bool, bool], str]:
    """(main, skip) -> the first turn's system prompt."""
    root = tmp_path_factory.mktemp("gateway-context-files")
    out: dict[tuple[bool, bool], str] = {}
    for skip in (True, False):
        for main in (True, False):
            base = root / ("skip" if skip else "read") / ("main" if main else "new")
            work = base / "work"
            work.mkdir(parents=True)
            (work / "AGENTS.md").write_text(PROJECT + "\n", encoding="utf-8")
            config: dict[str, Any] = {"terminal": {"cwd": str(work)},
                                      "onboarding": {"seen": {"profile_build_offered": True}}}
            if skip:
                config["gateway"] = {"platforms": {"telegram": {"skip_context_files": True}}}
            with started(base) as start:
                chat = start(main, [{"text": "Hello there, friend."}], config, {"TERMINAL_CWD": str(work)},
                             soul=SOUL)
                chat.say("Hello there.")
                out[(main, skip)] = _system(chat.log)
    return out


def test_skip_context_files_leaves_the_project_files_out_as_main(prompts: dict[tuple[bool, bool], str]) -> None:
    assert "MARKER-AGENTS-7731" in prompts[(True, False)] and "MARKER-AGENTS-7731" not in prompts[(True, True)]
    assert "MARKER-AGENTS-7731" in prompts[(False, False)] and "MARKER-AGENTS-7731" not in prompts[(False, True)]


def test_skip_context_files_keeps_the_soul_as_main(prompts: dict[tuple[bool, bool], str]) -> None:
    for skip in (True, False):
        assert ("MARKER-SOUL-4417" in prompts[(True, skip)]) == ("MARKER-SOUL-4417" in prompts[(False, skip)])
