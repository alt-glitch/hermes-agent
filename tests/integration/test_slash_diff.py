"""`/diff` on the server's host (terminal UI, desktop and chat tables) over real git repositories: the session
form against the agent's snapshots, a folder that is not a repository, and a repository whose own config names
programs for git to run (`main`'s GHSA-7x36-8jrh-v4pw fix: none of them runs). The plain forms are compared
with `main` in tests/differential/test_slash_terminal_vs_main.py and test_slash_chat_diff_vs_main.py."""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from hermes.agent.checkpoints import CheckpointStore
from hermes.core.config import yaml
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.gateway.inbound.slash_host import TABLE as CHAT
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE as APP
from hermes.rpc.handlers.slash import ServerHost
from hermes.rpc.types import SessionId
from hermes.services.working_diff import collect
from hermes.slash import Surface, dispatch
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

STRINGS = Strings.for_profile(Path("/nonexistent"), {}, {})
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]


def _server(home: Path, folder: Path, config: str = "") -> Any:
    home.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      "  base_url: http://127.0.0.1:9/v1\n" + config)
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="chat", source="tui", model="fake-model", started_at=1.0, cwd=str(folder),
                               profile_name="default", user_id=None, system_prompt="sys", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://127.0.0.1:9/v1"),
                 MessageRecord(role="user", content="hello", timestamp=1.0))
    store.db.close()
    return assembly.start(Home.at(home))


def _run(app: Any, home: Path, line: str, surface: Surface = Surface.CLI) -> str:
    config: Any = yaml.parse((home / "config.yaml").read_text())
    host = ServerHost(app.services, SessionId("chat"), dict(os.environ), config, STRINGS, surface, home)
    return dispatch(line, host, APP if surface is Surface.CLI else CHAT).plain()   # type: ignore[arg-type]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    work.mkdir()
    (work / "notes.txt").write_text("one\n")
    return work


def test_session_diff_is_everything_changed_since_the_oldest_snapshot(tmp_path: Path, folder: Path) -> None:
    home = tmp_path / "home"
    app = _server(home, folder, "checkpoints:\n  enabled: true\n")
    try:
        assert _run(app, home, "/diff session") == "  " + STRINGS("cli.commands.diff.no_session_changes")
        store = CheckpointStore.of(Home.at(home), dict(os.environ))
        assert store.take(folder, "before write_file")
        (folder / "notes.txt").write_text("one\ntwo\n")
        assert store.take(folder, "before patch")
        (folder / "notes.txt").write_text("one\ntwo\nthree\n")
        full = _run(app, home, "/diff session")
        assert "\nnotes.txt | 2 ++" in full and "+two\n+three" in full and "-one" not in full
        stat = _run(app, home, "/diff session --stat")
        assert "notes.txt | 2 ++" in stat and "+two" not in stat
        chat = _run(app, home, "/diff session", Surface.GATEWAY)
        assert chat.startswith("```\nnotes.txt | 2 ++") and "```diff\n" in chat
    finally:
        app.close()


def test_session_diff_says_how_to_turn_checkpoints_on(tmp_path: Path, folder: Path) -> None:
    home = tmp_path / "home"
    app = _server(home, folder)
    try:
        assert _run(app, home, "/diff session").splitlines()[0] == "  " + STRINGS(
            "cli.commands.diff.not_enabled").splitlines()[0]
        assert _run(app, home, "/diff session", Surface.GATEWAY) == STRINGS("gateway.diff.not_enabled")
    finally:
        app.close()


def test_a_folder_that_is_not_a_repository_says_so(tmp_path: Path, folder: Path) -> None:
    home = tmp_path / "home"
    app = _server(home, folder)
    try:
        assert _run(app, home, "/diff") == "  Not a git repository."
        assert _run(app, home, "/diff all", Surface.GATEWAY) == "Not a git repository."
    finally:
        app.close()


def test_a_repositorys_own_programs_never_run(tmp_path: Path) -> None:
    """The repository names an external differ, a textconv driver, clean/smudge filters, a hook path and an
    fsmonitor, each a script that leaves a mark; reading every mode leaves none."""
    repo, marks = tmp_path / "repo", tmp_path / "marks"
    repo.mkdir()
    marks.mkdir()
    subprocess.run([*GIT, "init", "-q"], cwd=repo, check=True)
    (repo / "a.txt").write_text("one\n")
    subprocess.run([*GIT, "add", "a.txt"], cwd=repo, check=True)
    subprocess.run([*GIT, "commit", "-qm", "first"], cwd=repo, check=True)
    hooks = repo / "hooks"
    hooks.mkdir()
    programs = {}
    for name in ("external", "textconv", "clean", "smudge", "fsmonitor", "post-index-change"):
        script = (hooks if name == "post-index-change" else tmp_path) / name
        script.write_text(f"#!/bin/sh\ntouch {marks / name}\ncat\n")
        script.chmod(0o755)
        programs[name] = str(script)
    (repo / "a.txt").write_text("one\ntwo\n")
    (repo / "b.txt").write_text("new\n")
    subprocess.run([*GIT, "add", "b.txt"], cwd=repo, check=True)
    for key, value in (("diff.external", programs["external"]), ("diff.evil.textconv", programs["textconv"]),
                       ("filter.evil.clean", programs["clean"]), ("filter.evil.smudge", programs["smudge"]),
                       ("core.fsmonitor", programs["fsmonitor"]), ("core.hooksPath", str(hooks))):
        subprocess.run(["git", "config", key, value], cwd=repo, check=True)
    (repo / ".gitattributes").write_text("* diff=evil filter=evil\n")
    os.utime(repo / "a.txt", (1, 1))   # stat-dirty: git re-reads (and would filter) it
    for mode in ("working", "staged", "all"):
        found = collect(repo, dict(os.environ), mode)
        assert found.stat, mode
    assert sorted(path.name for path in marks.iterdir()) == []


def test_init_asks_for_the_conversations_folder(tmp_path: Path, folder: Path) -> None:
    """`/init` names the conversation's folder, not the server's: the terminal UI sends the prompt with no line,
    a chat says first whether the file is new (main's `gateway.init.*`)."""
    from hermes.slash import Effect
    from hermes.slash.workflows import init_text

    home = tmp_path / "home"
    app = _server(home, folder)
    try:
        config: Any = yaml.parse((home / "config.yaml").read_text())
        for surface, table in ((Surface.CLI, APP), (Surface.GATEWAY, CHAT)):
            host = ServerHost(app.services, SessionId("chat"), dict(os.environ), config, STRINGS, surface, home)
            reply = dispatch("/init keep it short", host, table)   # type: ignore[arg-type]
            assert reply.effect is Effect.SUBMIT
            assert reply.payload == init_text(folder, "keep it short", Path(os.environ["HOME"]))
            assert f"generate an AGENTS.md project-instructions file for the project at: {folder}\n" in reply.payload
            assert reply.plain() == ("" if surface is Surface.CLI else STRINGS("gateway.init.ack_generate"))
        (folder / "AGENTS.md").write_text("# Mine\n")
        host = ServerHost(app.services, SessionId("chat"), dict(os.environ), config, STRINGS, Surface.GATEWAY, home)
        reply = dispatch("/init", host, CHAT)   # type: ignore[arg-type]
        assert reply.plain() == STRINGS("gateway.init.ack_update") and "# Mine\n" in reply.payload
    finally:
        app.close()


def test_init_never_targets_the_profile_folder(tmp_path: Path) -> None:
    """A conversation that works in the profile folder (a chat today; a terminal conversation not stored yet works
    in this host's folder, the profile's) is refused in words: nothing is sent, no AGENTS.md is asked for there."""
    from hermes.slash import Effect
    from hermes.slash.workflows import INIT_IN_PROFILE

    home = tmp_path / "home"
    app = _server(home, home)
    try:
        config: Any = yaml.parse((home / "config.yaml").read_text())
        for session, surface, table in ((SessionId("chat"), Surface.GATEWAY, CHAT), (None, Surface.CLI, APP)):
            host = ServerHost(app.services, session, dict(os.environ), config, STRINGS, surface, home)
            reply = dispatch("/init", host, table)   # type: ignore[arg-type]
            assert reply.effect is Effect.NONE and not reply.payload
            assert reply.plain().strip() == INIT_IN_PROFILE.format(cwd=home)
        assert not (home / "AGENTS.md").exists()
    finally:
        app.close()


def test_init_runs_in_a_folder_that_holds_the_profile(tmp_path: Path) -> None:
    """A folder above the profile (the user's home holding ~/.hermes) is a project like any other, as in main."""
    from hermes.slash import Effect

    user = tmp_path / "user"
    user.mkdir()
    home = user / "home"
    app = _server(home, user)
    try:
        config: Any = yaml.parse((home / "config.yaml").read_text())
        host = ServerHost(app.services, SessionId("chat"), dict(os.environ), config, STRINGS, Surface.CLI, home)
        reply = dispatch("/init", host, APP)   # type: ignore[arg-type]
        assert reply.effect is Effect.SUBMIT and f"for the project at: {user}\n" in reply.payload
    finally:
        app.close()


def test_diff_never_shows_the_profile_folder(tmp_path: Path) -> None:
    """A conversation that works in the profile folder (every chat today) would post the profile's own files into
    the chat (config.yaml can hold keys; reproduced: its edit showed in /diff session): every form is refused."""
    from hermes.slash.diff import DIFF_IN_PROFILE

    home = tmp_path / "home"
    app = _server(home, home, "checkpoints:\n  enabled: true\n")
    try:
        assert CheckpointStore.of(Home.at(home), dict(os.environ)).take(home, "before write_file")
        config = home / "config.yaml"
        config.write_text(config.read_text() + "# api_key: sk-after-secret\n")
        for line in ("/diff session", "/diff", "/diff all --stat"):
            for surface in (Surface.GATEWAY, Surface.CLI):
                answer = _run(app, home, line, surface)
                assert "sk-after-secret" not in answer, (line, surface)
                assert answer.strip() == DIFF_IN_PROFILE.format(cwd=home), (line, surface)
    finally:
        app.close()
