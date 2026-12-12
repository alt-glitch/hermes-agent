"""Pick a server and edit its live tool list in an actual terminal."""

import os
import sys
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import NEW, clean_env
from tests.integration.test_tools_mcp_manage import SERVER

from hermes.core.config.store import ConfigStore


@pytest.mark.skipif(os.name != "posix", reason="requires a pseudo-terminal")
def test_bare_picker_discovers_tools_and_the_checklist_persists(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    store = ConfigStore(tmp_path)
    store.set(("mcp_servers", "sample"), {"command": sys.executable, "args": [str(SERVER)]})
    env = clean_env(HERMES_HOME=str(tmp_path), HOME=str(tmp_path), LANG="C.UTF-8", TERM="xterm-256color")
    with Terminal.spawn([str(NEW), "mcp"], env=env, cwd=tmp_path, columns=100, lines=30) as term:
        term.wait_text("MCP servers (configured & plugin)")
        term.press("enter")
        term.wait_text("View tools")
        term.press("enter")
        term.wait_text("Select tools for 'sample'")
        term.type(" ")
        term.press("enter")
        term.wait_text("MCP servers (configured & plugin)", screen_only=True)
        term.press("esc")
        assert term.wait_exit(15) == 0
    selected = store.user()["mcp_servers"]["sample"]["tools"]["include"]
    assert len(selected) == 9 and "echo" not in selected and "add" in selected
