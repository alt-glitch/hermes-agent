"""The terminal backend picker through a real RPC server, with stand-in `docker`/`podman` CLIs on a PATH of their own.

From `main`'s `/api/tools/terminal/backends` and `/api/tools/terminal/backend` (hermes_cli/web_routers/tools.py,
#67203; 447ca80288: a container with no engine is `unavailable`, not "start Docker"): each row's readiness, the
active backend as config.yaml names it, and a choice written to `terminal.backend`.
"""

import stat
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import ConfigStore
from hermes.core.platform import is_container


def _tool(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home, a HOME without a Modal login, and a PATH that holds only the stand-ins (and the shell they need)."""
    home, user, tools = tmp_path / "home", tmp_path / "user", tmp_path / "bin"
    for directory in (home, user, tools):
        directory.mkdir()
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("HOME", str(user))
    for name in ("HERMES_DOCKER_BINARY", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "DAYTONA_API_KEY",
                 "TERMINAL_SSH_HOST", "TERMINAL_SSH_USER"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _rows(client: Client) -> dict[str, tuple[str, str, bool]]:
    listing = client.ok("tools.terminal.backends")
    rows = {row["name"]: (row["status"], row["detail"], row["active"]) for row in listing["backends"]}
    assert [name for name, (_s, _d, active) in rows.items() if active] == [listing["active"]]
    return rows


def test_each_backend_says_whether_it_is_ready_and_what_is_missing(isolated: Path) -> None:
    home, tools = isolated / "home", isolated / "bin"
    _tool(tools, "docker", "exit 0")
    (home / "config.yaml").write_text("terminal:\n  backend: ' Docker '\n  ssh_host: build.example.org\n")
    (home / ".env").write_text("MODAL_TOKEN_ID=id\nMODAL_TOKEN_SECRET=secret\n")
    with closing(Client(home)) as client:
        rows = _rows(client)
        assert list(rows) == ["local", "docker", "modal", "daytona", "ssh"]
        assert rows["local"] == ("ready", "", False)
        assert rows["docker"] == ("ready", "", True)
        assert rows["modal"] == ("ready", "", False)
        assert rows["daytona"] == ("needs_setup", "Set DAYTONA_API_KEY to use the Daytona backend.", False)
        assert rows["ssh"] == ("needs_setup", "Set terminal.ssh_user in config.yaml (or the matching TERMINAL_SSH_* "
                                              "env vars).", False)
        (home / ".env").write_text("TERMINAL_SSH_USER=ci\nDAYTONA_API_KEY=key\n")
        rows = _rows(client)
        assert rows["ssh"] == ("ready", "ci@build.example.org", False)
        assert rows["daytona"][0] == "ready"
        assert rows["modal"] == ("needs_setup", "Modal credentials not found — set MODAL_TOKEN_ID and "
                                                "MODAL_TOKEN_SECRET (or run `modal setup`).", False)
        (isolated / "user" / ".modal.toml").write_text("[default]\n")
        assert _rows(client)["modal"][0] == "ready"


@pytest.mark.parametrize(("name", "body", "detail"), [
    ("docker", "exit 1", "Docker not reachable — start Docker and retry."),
    ("podman", "exit 125", "Podman not reachable — run `podman machine start` and retry."),
    ("docker", "exec /bin/sleep 30", "Docker not responding (timed out)."),
])
def test_a_runtime_that_does_not_answer_needs_setup(isolated: Path, name: str, body: str, detail: str) -> None:
    if is_container():
        pytest.skip("inside a container an unreachable engine is `unavailable` (the next test)")
    _tool(isolated / "bin", name, body)
    with closing(Client(isolated / "home")) as client:
        assert _rows(client)["docker"] == ("needs_setup", detail, False)


def test_no_runtime_at_all(isolated: Path) -> None:
    with closing(Client(isolated / "home")) as client:
        status, detail, _active = _rows(client)["docker"]
    if is_container():
        assert status == "unavailable" and "Docker socket mounted" in detail
    else:
        assert status == "needs_setup"
        assert detail == "Docker CLI not found — install Docker Desktop, docker-ce, or Podman."


def test_an_unknown_backend_reads_as_local_and_a_choice_is_written(isolated: Path) -> None:
    home = isolated / "home"
    (home / "config.yaml").write_text("# mine\nterminal:\n  backend: vercel_sandbox\n  timeout: 60\n")
    with closing(Client(home)) as client:
        assert client.ok("tools.terminal.backends")["active"] == "local"
        client.ok("session.follow", {"session": None})
        assert client.ok("tools.terminal.select", {"backend": " SSH "}) == {"backend": "ssh"}
        assert client.events[-1] == {"kind": "config.changed", "keys": ["terminal.backend"]}
        assert _rows(client)["ssh"][2]
        before = (home / "config.yaml").read_text()
        assert client.fails("tools.terminal.select", {"backend": "nope"}) == "invalid_params"
        assert (home / "config.yaml").read_text() == before
    assert ConfigStore(home).user()["terminal"] == {"backend": "ssh", "timeout": 60}
    assert (home / "config.yaml").read_text().startswith("# mine")


def test_the_probe_runs_the_runtime_with_no_input_and_only_version(isolated: Path) -> None:
    log = isolated / "argv.log"
    _tool(isolated / "bin", "docker", f'echo "$@" >> {log}\nexit 0')
    with closing(Client(isolated / "home")) as client:
        assert _rows(client)["docker"][0] == "ready"
    assert log.read_text().splitlines() == ["version"]


def test_a_profile_run_elsewhere_is_neither_probed_nor_changed_here(isolated: Path) -> None:
    home = isolated / "home"
    log = isolated / "argv.log"
    _tool(isolated / "bin", "docker", f'echo "$@" >> {log}\nexit 0')
    (home / "config.yaml").write_text("terminal:\n  backend: docker\n")
    marker = home / "profiles_run_elsewhere" / "default.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    with closing(Client(home)) as client:
        assert client.fails("tools.terminal.backends") == "unsupported"
        assert client.fails("tools.terminal.select", {"backend": "local"}) == "unsupported"
    assert not log.exists()
    assert (home / "config.yaml").read_text() == "terminal:\n  backend: docker\n"
