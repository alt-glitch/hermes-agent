"""`/curator` and `/kanban` over a host that runs `hermes <subcommand>` for real (`ServerHost.hermes`, the desktop's
maintenance route) on a generated home: what `main`'s `run_slash` and its gateway add around the board's own command
(the curated help, a quoted title, the usage-error heading, the chat's length cap, a created card's subscription)."""

import os
import re
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config import yaml
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE, ServerHost
from hermes.slash import Surface, dispatch, subcommands

STRINGS = Strings.for_profile(Path("/nonexistent"), {}, {})


class Chat(ServerHost):
    """A chat host whose subscriptions are recorded (the gateway's own is exercised by the gateway differential)."""

    subscribed: list[tuple[str, str | None]]
    allowed = True

    def subscribe(self, task: str, board: str | None) -> bool:
        self.subscribed.append((task, board))
        return self.allowed


@pytest.fixture
def server(tmp_path: Path) -> Any:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      "  base_url: http://127.0.0.1:9/v1\n")
    app = assembly.start(Home.at(home))
    yield app, home
    app.close()


def _host(server: Any, kind: type[ServerHost] = ServerHost) -> Any:
    app, home = server
    config: Any = yaml.parse((home / "config.yaml").read_text())
    environ = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    return kind(app.services, None, environ, config, STRINGS, Surface.CLI, home)


def test_kanban_runs_the_boards_own_command_in_the_profile(server: Any) -> None:
    host = _host(server)
    assert dispatch("/kanban", host, TABLE).plain().strip() == subcommands.KANBAN_HELP
    assert dispatch("/kanban ?", host, TABLE).plain().strip() == subcommands.KANBAN_HELP
    created = dispatch("/kanban create 'Walk the coast'", host, TABLE).plain()
    card = re.search(r"Created (t_[0-9a-f]+)", created)
    assert card is not None
    assert "Walk the coast" in dispatch(f"/kanban show {card.group(1)}", host, TABLE).plain()
    assert (server[1] / "kanban.db").is_file()
    usage = dispatch("/kanban show", host, TABLE).plain()
    assert usage.startswith("⚠ /kanban usage error\n") and "task_id" in usage
    assert dispatch('/kanban create "unclosed', host, TABLE).plain().startswith("(._.) kanban error:")


def test_curator_defaults_to_its_status(server: Any) -> None:
    host = _host(server)
    status = dispatch("/curator", host, TABLE).plain()
    assert status == dispatch("/curator status", host, TABLE).plain() and status.startswith("curator:")


def test_a_chat_subscribes_to_the_card_it_creates_and_is_cut_to_a_message(server: Any) -> None:
    host = _host(server, Chat)
    host.subscribed = []
    answer = subcommands.kanban_chat(_call(host, "create --triage 'Walk the coast'"))
    task = re.search(r"Created (t_[0-9a-f]+)", answer.plain())
    assert task is not None and host.subscribed == [(task.group(1), None)]
    assert answer.plain().rstrip().endswith(STRINGS("gateway.kanban.subscribed_suffix", task_id=task.group(1)))
    host.allowed = False
    quiet = subcommands.kanban_chat(_call(host, "--board default create 'Second'"))
    assert host.subscribed[-1][1] == "default" and "subscribed" not in quiet.plain()
    for n in range(40):
        subcommands.kanban_chat(_call(host, f"create 'card {n} {'x' * 120}'"))
    listing = subcommands.kanban_chat(_call(host, "list")).plain()
    assert len(listing) <= subcommands.CHAT_LIMIT + 1 + len(STRINGS("gateway.kanban.truncated_suffix")) + 1
    assert listing.rstrip().endswith(STRINGS("gateway.kanban.truncated_suffix"))


def _call(host: Any, args: str) -> Any:
    from hermes.slash import registry
    from hermes.slash.reply import Call

    command = registry().resolve("kanban")
    assert command is not None
    return Call(command, "kanban", args, host)


@pytest.mark.parametrize("line", ["/kanban -p other list", "/kanban --profile other list",
                                  "/kanban --profile=other list", "/curator -p other status",
                                  "/curator status --profile other", "/curator pause -p other",
                                  "/curator pause --profile=other"])
def test_a_slash_command_never_runs_for_another_profile(server: Any, line: str) -> None:
    """`hermes` takes `-p`/`--profile` anywhere in its argv; a slash command's words never choose the profile."""
    _app, home = server
    other = home / "profiles" / "other"
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("model:\n  default: fake-model\n")
    answer = dispatch(line, _host(server), TABLE).plain()
    assert "unrecognized arguments" in answer and "runs for this profile" in answer
    assert sorted(path.name for path in other.iterdir()) == ["config.yaml"]


def test_the_host_itself_never_runs_for_another_profile(server: Any) -> None:
    """The gateway's own `hermes kanban --board <b> notify-...` calls take the board from the chat's words."""
    _app, home = server
    other = home / "profiles" / "other"
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("model:\n  default: fake-model\n")
    status, text = _host(server).hermes("curator", "pause", "-p", "other")
    assert status == subcommands.USAGE_ERROR and "runs for this profile" in text
    assert _host(server).hermes("kanban", "--board", "-p", "other", "notify-list", "t_1")[0] == subcommands.USAGE_ERROR
    assert sorted(path.name for path in other.iterdir()) == ["config.yaml"]


def test_a_sticky_profile_never_redirects_a_slash_command(server: Any) -> None:
    """`hermes profile use other` writes `<root>/active_profile`; a bare `hermes` under the root follows it, but the
    server's commands run for the server's own profile."""
    _app, home = server
    other = home / "profiles" / "other"
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("model:\n  default: fake-model\n")
    (home / "active_profile").write_text("other\n")
    assert dispatch("/curator pause", _host(server), TABLE).plain() == "curator: paused"
    assert sorted(path.name for path in other.iterdir()) == ["config.yaml"]
    assert (home / "skills" / ".curator_state").is_file()


@pytest.mark.parametrize("line", ["/kanban watch", "/kanban tail t_00000001", "/kanban --board default watch",
                                  "/kanban daemon --force", "/kanban daemon --interval 5 --fo", "/kanban -- watch",
                                  "/kanban --bo default watch", "/kanban --boa=default watch",
                                  "/kanban --board default -- tail t_1"])
def test_a_following_board_verb_is_refused_instead_of_never_answering(server: Any, line: str) -> None:
    answer = dispatch(line, _host(server), TABLE).plain()
    assert "follows the board until it is stopped" in answer and "hermes kanban " in answer
    assert "follows the board" not in dispatch("/kanban comment t_1 watch", _host(server), TABLE).plain()
    assert "DEPRECATED" in dispatch("/kanban daemon", _host(server), TABLE).plain()
