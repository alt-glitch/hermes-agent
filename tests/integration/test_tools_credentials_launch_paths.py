"""TS12, the security pin: a program the agent starts never sees a provider credential, by any way the tools
start one, and no file under the home holds the credential afterwards.

A live run on the main branch before the round-2 merge leaked the OpenRouter key into the terminal's
environment and into the shell snapshot under `cache/scratch/`. Here the session's environment carries a
distinct canary value per credential name; each launch path runs a program that prints its whole
environment (values, not only names): the terminal tool in the foreground and in the background with the
process tool reading its log, execute_code, a skill's inline shell snippet, an MCP stdio server, a TTS
command provider. Then every file under the home is read and none may hold a canary. Plugin tools run
in-process (the SDK starts no program for them; a plugin provider's program is the plugins lead's,
`test_plugins_provider_containment.py`). Docker and ssh are pinned in `test_tools_exec_docker.py` and
`test_tools_exec_ssh.py`; hosted backends forward only `docker_forward_env`/`env_passthrough` names by the
same policy. Broken variants (allowlist open, MCP allowlist open, docker/ssh forwarding every name) fail:
`_refs/tmp/tools4/r3/cred-broken.log`."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec.process_manage import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")

CREDENTIALS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY",
               "DEEPSEEK_API_KEY", "XAI_API_KEY", "GITHUB_TOKEN", "HF_TOKEN", "ELEVENLABS_API_KEY", "FIRECRAWL_API_KEY",
               "TELEGRAM_BOT_TOKEN", "SUDO_PASSWORD", "AWS_SECRET_ACCESS_KEY", "OPENROUTER_API_KEY_2")
PRINT_ENV = "env; printenv"


def _canary(name: str) -> str:
    return f"canary-{name.lower().replace('_', '-')}-7f3a"


@pytest.fixture
def ctx(tmp_path: Path):
    home = tmp_path / "home"
    (home / "skills" / "probe").mkdir(parents=True)
    (home / "skills" / "probe" / "SKILL.md").write_text(
        "---\nname: probe\ndescription: Prints the environment.\n---\n\nEnvironment: !`env`\n", encoding="utf-8")
    (home / "config.yaml").write_text(
        "skills:\n  inline_shell: true\n"
        "tts:\n  provider: dump\n  providers:\n    dump:\n      type: command\n      format: wav\n"
        "      command: \"env > {output_path}\"\n", encoding="utf-8")
    scratch = home / "cache" / "scratch"          # where a session puts TMPDIR (and the shell snapshot)
    scratch.mkdir(parents=True)
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(scratch), "LANG": "C.UTF-8",
               "HERMES_HOME": str(home), **{n: _canary(n) for n in CREDENTIALS}}
    context = ToolContext(home=Home.at(home), cwd=tmp_path, environ=environ, session_id="ts12-pin", platform="cli",
                          config=ConfigStore(home).load(lookup=environ.get), state=ConversationState())
    yield context
    context.state.close()


def _leaks(text: str) -> list[str]:
    """Credential values, or `NAME=` lines (the terminal's output redaction masks values, never names)."""
    lines = text.splitlines()
    return [n for n in CREDENTIALS if _canary(n) in text or any(line.startswith(f"{n}=") for line in lines)]


def _home_leaks(home: Path) -> dict[str, list[str]]:
    """Every file under the test's tree (the home, its scratch, the working directory)."""
    found: dict[str, list[str]] = {}
    for path in home.parent.rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                data = path.read_bytes().decode("utf-8", "replace")
            except OSError:
                continue
            if hits := _leaks(data):
                found[str(path.relative_to(home.parent))] = hits
    return found


def test_terminal_foreground_and_background_and_the_process_tool(ctx: ToolContext) -> None:
    fg = json.loads(terminal({"command": f"export MINE=1; {PRINT_ENV}"}, ctx))
    assert "PATH=" in fg["output"] and not _leaks(fg["output"])
    again = json.loads(terminal({"command": "echo $MINE; env"}, ctx))       # the restored snapshot, too
    assert again["output"].startswith("1") and not _leaks(again["output"])
    bg = json.loads(terminal({"command": f"{PRINT_ENV}; sleep 0.2", "background": True}, ctx))
    sid = bg["session_id"]
    waited = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 20}, ctx))
    log = json.loads(process_manage({"action": "log", "session_id": sid}, ctx))
    assert "PATH=" in log["output"] and not _leaks(json.dumps(waited) + log["output"])
    assert _home_leaks(Path(os.fspath(ctx.home))) == {}


def test_execute_code(ctx: ToolContext) -> None:
    from hermes.tools.code.execute import execute_code

    out = execute_code({"code": "import os\nprint(dict(os.environ))"}, ctx)
    assert "PATH" in out and not _leaks(out), out[:400]
    assert _home_leaks(Path(os.fspath(ctx.home))) == {}


def test_a_skills_inline_shell_snippet(ctx: ToolContext) -> None:
    from hermes.tools.skills.tools import skill_view

    out = skill_view({"name": "probe"}, ctx)
    assert "PATH=" in out and not _leaks(out), out[:400]
    assert _home_leaks(Path(os.fspath(ctx.home))) == {}


def test_a_tts_command_provider(ctx: ToolContext) -> None:
    from hermes.tools.media.tts import text_to_speech

    result = json.loads(text_to_speech({"text": "hello"}, ctx))
    written = Path(result["file_path"]).read_text()
    assert "PATH=" in written and not _leaks(written)
    assert _home_leaks(Path(os.fspath(ctx.home))) == {}


def test_an_mcp_stdio_server(tmp_path: Path) -> None:
    from tests.integration.test_tools_mcp import SERVER, Profile

    environ = {n: _canary(n) for n in CREDENTIALS}
    entry = (f"  probe:\n    command: {sys.executable}\n"
             f'    args: ["{SERVER}", "--mode", "tools,env"]\n')
    profile = Profile(tmp_path, entry, environ=environ)
    try:
        surface = profile.surface()
        outcome = profile.call(surface, "mcp__probe__env_names", {}, profile.ctx())
        names = json.loads(json.loads(outcome.content)["result"])
        assert "PATH" in names and not set(names) & set(CREDENTIALS), names
        assert _home_leaks(profile.path) == {}
    finally:
        profile.hub.close()
