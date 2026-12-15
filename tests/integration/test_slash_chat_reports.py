"""A chat's `/usage`, `/context`, `/version` and `/rollback` on the server's host (`ServerHost` on the messaging
surface, as `gateway.inbound.slash_host.GatewayHost` is) over stored conversations the server has not opened:
the forms `main`'s gateway answers when it holds no agent for the chat (`gateway/slash_commands_status.py`,
`_handle_rollback_command`), in its words. The forms after a turn are compared with main's gateway in
tests/differential/test_slash_gateway_vs_main.py."""

from pathlib import Path
from typing import Any

import pytest

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.gateway.inbound.slash_host import TABLE
from hermes.rpc import assembly
from hermes.rpc.handlers.processes import PROFILE_FOLDER
from hermes.rpc.handlers.slash import ServerHost
from hermes.rpc.types import SessionId
from hermes.slash import Surface, dispatch
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

STRINGS = Strings.for_profile(Path("/nonexistent"), {}, {})


def _server(home: Path, config: str = "", cwd: str | None = None) -> Any:
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      "  base_url: http://127.0.0.1:9/v1\n" + config)
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="chat", source="telegram", model="fake-model", started_at=1.0, cwd=cwd,
                               profile_name="default", user_id=None, system_prompt="sys", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://127.0.0.1:9/v1"),
                 MessageRecord(role="user", content="hello there, how are you today?", timestamp=1.0))
    store.append("chat", MessageRecord(role="assistant", content="Very well, thank you for asking.", timestamp=2.0))
    store.db.close()
    return assembly.start(Home.at(home))


@pytest.fixture
def server(tmp_path: Path) -> Any:
    app = _server(tmp_path)
    yield app, tmp_path
    app.close()


def _run(app: Any, home: Path, session: str | None, line: str) -> str:
    from hermes.core.config import yaml

    config = yaml.parse((home / "config.yaml").read_text())
    host = ServerHost(app.services, SessionId(session) if session else None, {}, config, STRINGS, Surface.GATEWAY, home)
    return dispatch(line, host, TABLE).plain().strip("\n")   # type: ignore[arg-type]  # the chat's own table


def test_usage_and_context_of_a_conversation_the_server_has_not_open(server: Any) -> None:
    """main's gateway with no resident agent: a rough count over the stored user and assistant rows."""
    app, home = server
    usage = _run(app, home, "chat", "/usage")
    assert usage.splitlines()[:2] == [STRINGS("gateway.usage.header_session_info"),
                                      STRINGS("gateway.usage.label_messages", count=2)]
    assert usage.endswith(STRINGS("gateway.usage.detailed_after_first"))
    context = _run(app, home, "chat", "/context").splitlines()
    assert context[0] == STRINGS("gateway.context.header")
    assert context[2].startswith("Estimated context: ~") and context[2].endswith("tokens across 2 messages")
    assert context[3] == STRINGS("gateway.context.detail_after_first")


def test_usage_and_context_of_a_chat_with_nothing_stored(server: Any) -> None:
    app, home = server
    assert _run(app, home, "fresh", "/usage") == STRINGS("gateway.usage.no_data")
    assert _run(app, home, "fresh", "/context") == STRINGS("gateway.context.no_data")
    assert _run(app, home, None, "/context all") == STRINGS("gateway.context.no_data")


def test_usage_subcommands_are_refused_in_mains_words(server: Any) -> None:
    app, home = server
    assert _run(app, home, "chat", "/usage weekly") == STRINGS("gateway.usage.unknown_subcommand", args="weekly")
    assert _run(app, home, "chat", "/usage reset --force") == STRINGS("gateway.usage.reset_wrong_provider")


def test_a_chat_reads_the_version_label_alone(server: Any) -> None:
    app, home = server
    label = _run(app, home, "chat", "/version")
    assert label.startswith("Hermes Agent v") and "\n" not in label


def test_rollback_says_how_to_turn_checkpoints_on(server: Any) -> None:
    app, home = server
    for line in ("/rollback", "/rollback 1", "/rollback 1 --all"):
        assert _run(app, home, None, line) == STRINGS("gateway.rollback.not_enabled"), line


def test_rollback_with_checkpoints_on_and_none_taken(tmp_path: Path) -> None:
    """A chat not stored yet lists nothing in the host's folder; one whose directory has no snapshot says so
    for a number, a hash or `--all`, and a number past the list is refused before anything is restored."""
    app = _server(tmp_path, "checkpoints:\n  enabled: true\n")
    try:
        assert _run(app, tmp_path, None, "/rollback") == f"No checkpoints found for {tmp_path}"
        assert _run(app, tmp_path, None, "/rollback 1") == STRINGS("gateway.rollback.none_found", cwd=tmp_path)
        listed = _run(app, tmp_path, "chat", "/rollback")
        assert listed.startswith("No checkpoints found for ")
        cwd = listed.removeprefix("No checkpoints found for ")
        for line in ("/rollback 1", "/rollback abcd1234", "/rollback 2 --force"):
            assert _run(app, tmp_path, "chat", line) == STRINGS("gateway.rollback.none_found", cwd=cwd), line
    finally:
        app.close()


def test_rollback_all_never_overwrites_the_profile_folder(tmp_path: Path) -> None:
    """A chat conversation that works in the profile folder (the gateway opens chats without a directory yet:
    plans/gateway-v1.md "From slash ~18:30") has the server's own files in its snapshots. `--all` would put
    every one back under the running server, and so would a plain restore when no agent write was recorded
    (`main`'s full-restore fallback). Both are refused in words and nothing changes."""
    import os

    from hermes.agent.checkpoints import CheckpointStore

    app = _server(tmp_path, "checkpoints:\n  enabled: true\n", cwd=str(tmp_path))   # as the engine opens it
    try:
        listed = _run(app, tmp_path, "chat", "/rollback")
        cwd = Path(listed.removeprefix("No checkpoints found for "))
        assert cwd == tmp_path
        assert CheckpointStore.of(Home.at(tmp_path), dict(os.environ)).take(cwd, "before write_file")
        config = tmp_path / "config.yaml"
        config.write_text(config.read_text() + "# changed after the snapshot\n")
        before = config.read_text()
        for line in ("/rollback 9", "/rollback ²", "/rollback 0"):   # refused before the folder is looked at
            assert _run(app, tmp_path, "chat", line) == STRINGS("gateway.rollback.invalid_number", max=1), line
        for line in ("/rollback 1 --all", "/rollback 1 --force", "/rollback 1"):
            answer = _run(app, tmp_path, "chat", line)
            assert answer == STRINGS("gateway.rollback.restore_failed", error=PROFILE_FOLDER.format(cwd=cwd)), line
            assert config.read_text() == before
    finally:
        app.close()
