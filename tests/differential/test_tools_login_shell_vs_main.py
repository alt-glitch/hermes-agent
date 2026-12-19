"""The terminal starts from the user's login shell, as `main`'s does.

`main` captures a `bash -l` snapshot once per environment (`terminal_backends/environment.py` `init_session`): it
sources `terminal.shell_init_files`, or with `auto_source_bashrc` (on by default) ~/.profile, ~/.bash_profile and
~/.bashrc (`terminal_backends/local.py` `_resolve_shell_init_files`), and keeps exports, functions and aliases for
every later command. So a PATH entry, a variable, a function or an alias from the user's profile is there in every
command, even when Hermes was not started from that shell (the desktop app, a gateway service). One scripted
`hermes -z` conversation runs through both trees with a scratch HOME holding such a profile."""

import re
from pathlib import Path

import pytest
from tests.differential import oneshot

pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")]

COMMAND = 'echo "$LOGIN_MARK $RC_MARK"; hello; mark_fn; greet'
STEPS = [
    {"tool_calls": [{"name": "terminal", "arguments": {"command": COMMAND}}]},
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "cd /tmp && " + COMMAND}}]},
    {"text": "done"},
]


def _home(root: Path) -> Path:
    home = root / "account"
    (home / "bin").mkdir(parents=True)
    (home / ".profile").write_text('export LOGIN_MARK=from-profile\nexport PATH="$HOME/bin:$PATH"\n')
    (home / ".bashrc").write_text("export RC_MARK=from-rc\nmark_fn() { echo from-function; }\n"
                                  "alias greet='echo from-alias'\n")
    hello = home / "bin" / "hello"
    hello.write_text("#!/bin/sh\necho from-home-bin\n")
    hello.chmod(0o755)
    return home


def results(requests: list[dict]) -> list[str]:
    """What each terminal call answered; bash's line number in its own wrapper script masked (the two trees' wrappers
    differ in length, as in test_tools_exec_vs_main)."""
    return [re.sub(r"bash: line \d+:", "bash: line N:", str(m["content"]))
            for m in requests[-1]["messages"] if m.get("role") == "tool"]


def test_the_users_login_profile_reaches_the_commands_as_in_main(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """The profile's exports and PATH reach every command; its functions and aliases reach the first one only,
    because each command saves the exports alone back into the snapshot (`main`'s behaviour, kept)."""
    monkeypatch.setenv("HOME", str(_home(tmp_path)))
    main = oneshot.invoke("main", tmp_path, "go", STEPS, "approvals:\n  mode: off\n")
    ours = oneshot.invoke("ours", tmp_path, "go", STEPS, "approvals:\n  mode: off\n")
    assert main[0] == ours[0] == 0, (main, ours)
    theirs, mine = results(main[2]), results(ours[2])
    assert "from-profile from-rc\\nfrom-home-bin\\nfrom-function\\nfrom-alias" in theirs[0], theirs
    assert "from-profile from-rc\\nfrom-home-bin\\n" in theirs[1] and "mark_fn: command not found" in theirs[1]
    assert mine == theirs
