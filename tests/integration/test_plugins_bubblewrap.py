"""The Bubblewrap port (`plugins/bubblewrap`) through the real host and a real session, with real bwrap.

What the differential test against `main` cannot reach through `hermes -z` is here: a tracked directory the mounts
hide is reset to the initial one with main's note; closing the conversation kills its live sandboxes and removes the
backend's state dir; a setting of the wrong type stops the backend naming the key (main's ValueError); doctor and the
availability check answer as main's provider did (sandbox.py BubblewrapEnvironment.execute/_reset_masked_cwd/cleanup,
load_bubblewrap_config, __init__.py doctor_checks/is_available).
"""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from tests.integration.test_agent_delegation import ONE_SHOT, provider, tool_results

from hermes.agent import Session
from hermes.plugins import Plugins
from hermes.plugins.bindings.terminal import plugin_terminals

SOURCE = Path(__file__).resolve().parents[2] / "plugins" / "bubblewrap"


def _bwrap_works() -> bool:
    bwrap = shutil.which("bwrap")
    return bool(bwrap and shutil.which("prlimit")) and subprocess.run(
        [str(bwrap), "--unshare-user", "--ro-bind", "/", "/", "true"], capture_output=True, check=False).returncode == 0


pytestmark = pytest.mark.skipif(not _bwrap_works(), reason="bwrap with unprivileged user namespaces is not available")


def install(home: Path, work: Path, settings: str = "") -> None:
    shutil.copytree(SOURCE, home / "plugins" / "bubblewrap", ignore=shutil.ignore_patterns("__pycache__"))
    with (home / "config.yaml").open("a") as config:
        config.write(f"terminal:\n  backend: bubblewrap\n  cwd: {work}\nplugins:\n  enabled: [bubblewrap]\n"
                     + (f"  entries:\n    bubblewrap:\n      settings:\n{settings}" if settings else ""))


def terminal(command: str) -> dict:
    return {"tool_calls": [{"name": "terminal", "arguments": {"command": command}}]}


def test_a_directory_the_mounts_hide_is_reset_with_mains_note(tmp_path: Path) -> None:
    # /tmp is fresh in every sandbox: a directory made there by one command is gone in the next even when the host
    # has the same path, so the next command would fail to enter it.
    host_twin = Path("/tmp") / f"hermes-bwrap-twin-{tmp_path.name}"
    queues = {"": [terminal(f"mkdir -p {host_twin} && cd {host_twin} && pwd"), terminal("pwd"), {"text": "done"}]}
    host_twin.mkdir(exist_ok=True)
    try:
        with provider(tmp_path, queues) as (home, environ, work, _log):
            install(home.path, work)
            with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
                session.run_turn("Go.")
                first, second = tool_results(session)
    finally:
        host_twin.rmdir()
    assert first["output"].rstrip().endswith(str(host_twin))
    assert second["output"].startswith(f"[bubblewrap: working directory {host_twin} is not visible inside the "
                                       f"sandbox; reset to {work}]")
    assert second["output"].rstrip().endswith(str(work))


def test_closing_the_conversation_kills_its_sandboxes_and_removes_its_state(tmp_path: Path) -> None:
    queues = {"": [terminal("ls -d \"$TMPDIR\"; pwd"), {"text": "done"}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        install(home.path, work)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Go.")
            (result,) = tool_results(session)
            states = [p for p in (home.path / "sandboxes").glob("bwrap-*") if p.is_dir()]
        after = list((home.path / "sandboxes").glob("bwrap-*"))
    assert result["exit_code"] == 0 and len(states) == 1
    assert after == []


def test_a_setting_of_the_wrong_type_stops_the_backend_naming_the_key(tmp_path: Path) -> None:
    queues = {"": [terminal("touch should-not-exist"), {"text": "done"}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        install(home.path, work, "        memory_mb: '2048'\n")
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Go.")
            (result,) = tool_results(session)
    assert "plugins.entries.bubblewrap.settings.memory_mb must be a whole number (got '2048')" in json.dumps(result)
    assert not (work / "should-not-exist").exists()


def test_doctor_rows_and_the_check_answer_as_mains_provider(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    install(home, work, "        profile: sandboxed\n")
    from hermes.core.home import Home

    plugins = Plugins.open(Home.at(home), {"PATH": "/usr/bin:/bin"})
    row = plugin_terminals(plugins).get("bubblewrap")
    assert row is not None and row.unavailable() is None
    rows = row.doctor()
    plugins.close()
    assert [r.label for r in rows] == ["bwrap", "bwrap sandbox probe", "bubblewrap settings", "hidden from commands"]
    assert rows[0].ok and rows[0].detail.startswith("(found: bubblewrap ")
    assert rows[1].ok and rows[1].detail == "(ok)"
    assert not rows[2].ok
    assert rows[2].detail == ("(Unknown plugins.entries.bubblewrap.settings.profile 'sandboxed'. Valid profiles: "
                              "restricted, workspace, network)")


def test_the_hermes_home_is_hidden_but_what_the_user_handed_over_shows(tmp_path: Path) -> None:
    """Built outside /tmp (which every sandbox replaces), so only the backend's own overlay can hide the home."""
    root = Path(tempfile.mkdtemp(prefix="hermes-bwrap-test-", dir="/var/tmp"))
    try:
        queues = {"": [terminal("cat \"$HERMES_HOME/.env\" 2>&1; ls -A \"$HERMES_HOME\" | tr '\\n' ' '; echo; "
                                "cat \"$HERMES_HOME/attachments/a1/brief.txt\" \"$HERMES_HOME/cache/images/cat.png\"; "
                                "touch \"$HERMES_HOME/attachments/a1/planted\" 2>&1; echo end"), {"text": "done"}]}
        with provider(root, queues) as (home, environ, work, _log):
            install(home.path, work)
            (home.path / "attachments" / "a1").mkdir(parents=True)
            (home.path / "attachments" / "a1" / "brief.txt").write_text("the brief\n")
            (home.path / "cache" / "images").mkdir(parents=True)
            (home.path / "cache" / "images" / "cat.png").write_text("png bytes\n")
            with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
                session.run_turn("Go.")
                (result,) = tool_results(session)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    output = result["output"]
    assert "OPENAI_API_KEY" not in output and "No such file or directory" in output.splitlines()[0]
    listing = output.splitlines()[1].split()
    assert "config.yaml" not in listing and ".env" not in listing and "attachments" in listing
    assert "the brief" in output and "png bytes" in output
    assert "Read-only file system" in output
