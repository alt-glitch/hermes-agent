"""`/context` names the SOUL.md a conversation's prompt carries even where project files are not read (a chat with no
workdir, `skip_context_files`): main's breakdown lists the home's SOUL.md in a chat (slash, 2026-12-13 17:00, gap
1). Before, the file list was only kept when project files were read, so a chat listed nothing while its prompt
carried SOUL.md."""

import os
from pathlib import Path

import pytest

from hermes.agent.prompt.build import Extras, build
from hermes.agent.prompt.types import Host, PromptInputs
from hermes.core.clock import Instant
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home


@pytest.mark.parametrize("skip_project_files", [False, True])
def test_the_soul_a_prompt_carries_is_listed(tmp_path: Path, skip_project_files: bool) -> None:
    home, cwd = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    cwd.mkdir()
    (home / "SOUL.md").write_text("You are Ada, a careful reviewer.\n")
    (cwd / "AGENTS.md").write_text("# Rules\nUse tabs.\n")
    env = {"HOME": str(tmp_path), "TZ": "UTC", "PATH": os.environ.get("PATH", "")}
    inputs = PromptInputs(home=Home.at(home), cwd=cwd, scratch=home / "scratch",
                          config=ConfigStore(home).load(lookup=env.get), environ=env, model="m", provider="p",
                          platform="telegram", session_id="s", started=Instant(1_800_000_000),
                          tool_names=frozenset(), host=Host("Linux", wsl=False, windows=False))
    snapshot = build(inputs, Extras(oneshot=False, toolchain="", explain_files=True, now=inputs.started,
                                    skip_context_files=skip_project_files, load_soul=True))
    assert "You are Ada" in snapshot.text
    listed = [f.label for f in snapshot.files]
    assert "SOUL.md" in listed
    assert ("AGENTS.md" in " ".join(listed)) is not skip_project_files
