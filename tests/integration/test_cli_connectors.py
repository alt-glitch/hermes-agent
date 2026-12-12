"""Complete CLI parsing and profile access against the scripted connector providers."""

import io
import os
import sys
from pathlib import Path

import pytest
from tests.integration.test_tools_connectors import GATEWAY, PORTAL, Script, _account

from hermes.cli.argv import scan
from hermes.cli.commands import connectors
from hermes.cli.entry import run
from hermes.tools.net import Http


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Script:
    script = Script(tmp_path)
    monkeypatch.setattr(Http, "request", script.send)
    return script


def _run(service: Script, *args: str) -> int:
    home = service.ctx.home.path
    result = run(scan(["connectors", *args]), {"HOME": str(home.parent), "HERMES_HOME": str(home),
                                               "PATH": os.environ["PATH"]})
    assert not service.routes
    return result


@pytest.mark.parametrize("args", [(), ("list",), ("ls",)])
def test_catalog(service: Script, args: tuple[str, ...], capsys: pytest.CaptureFixture[str]) -> None:
    service.queue(GATEWAY + "?limit=50", {"items": [{"connector": "sheets", "connected": False},
                                                    {"connector": "docs", "connected": True}]}, method="GET")
    assert _run(service, *args) == 0
    assert capsys.readouterr().out == "docs    connected\nsheets  not connected\n"


@pytest.mark.parametrize("retired", [False, True])
def test_accounts(service: Script, capsys: pytest.CaptureFixture[str], retired: bool) -> None:
    rows = [_account(alias=None, label="W\x1b[2J\nork"), _account(alias="old", disabled=True),
            _account(connector="docs2", alias="other")]
    service.queue(PORTAL + "/accounts", {"accounts": rows}, method="GET")
    assert _run(service, "accounts", "Docs", *(["--all"] if retired else [])) == 0
    output = capsys.readouterr().out
    assert "(unnamed)" in output and "other" not in output and "\x1b" not in output
    assert ("(retired)" in output and "old" in output) if retired else "1 retired (use --all to list)" in output


def test_connect_tracks_new_id_during_eventual_consistency(service: Script, capsys: pytest.CaptureFixture[str],
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = []
    monkeypatch.setattr(connectors.time, "sleep", sleeps.append)
    link = "https://auth.example.test/finish"
    started = _account(status="initiated", connectUrl=link, active=False)
    service.queue(GATEWAY + "/connections", {"results": [started]})
    for status in (404, 429):
        service.queue(GATEWAY + "/accounts/doc-1", {}, status=status, method="GET")
    service.queue(GATEWAY + "/accounts/doc-1", _account(), method="GET")
    assert _run(service, "connect", "docs", "--alias", "project") == 0
    assert service.payloads[0] == {"connectors": ["docs"], "alias": "project", "reinitiate": False}
    assert sleeps == [2, 2]
    output = capsys.readouterr().out
    assert output.count(link) == 1 and "account project is connected." in output


def test_repair_targets_only_named_live_account(service: Script, capsys: pytest.CaptureFixture[str]) -> None:
    def accounts() -> None:
        service.queue(PORTAL + "/accounts", {"accounts": [_account(alias="old", disabled=True),
                                                         _account(alias=None)]}, method="GET")

    accounts()
    assert _run(service, "connect", "docs", "--reconnect") == 0
    assert "Nothing to repair" in capsys.readouterr().out
    accounts()
    assert _run(service, "connect", "docs", "--reconnect", "--alias", "old") == 1
    accounts()
    service.queue(GATEWAY + "/connections", {"results": [_account()]})
    assert _run(service, "connect", "docs", "--reconnect", "--force", "--alias", "Work") == 0
    assert service.payloads[-1] == {"connectors": ["docs"], "connectionId": "doc-1", "reinitiate": True}


@pytest.mark.parametrize("outcome", ["expired", "wrong-id", "interrupted"])
def test_sign_in_failure(service: Script, capsys: pytest.CaptureFixture[str], outcome: str,
                         monkeypatch: pytest.MonkeyPatch) -> None:
    started = _account(status="initiated", connectUrl="https://auth.example.test/finish")
    service.queue(GATEWAY + "/connections", {"results": [started]})
    if outcome == "interrupted":
        def stop(_: float) -> None:
            raise KeyboardInterrupt
        monkeypatch.setattr(connectors.time, "sleep", stop)
        service.queue(GATEWAY + "/accounts/doc-1", started, method="GET")
        assert _run(service, "connect", "docs") == 130
        assert "Stopped waiting" in capsys.readouterr().out
    else:
        reply = _account(connectionId="other") if outcome == "wrong-id" else _account(status="expired",
                                                                                      statusReason="Link expired")
        service.queue(GATEWAY + "/accounts/doc-1", reply, method="GET")
        assert _run(service, "connect", "docs") == 1
        assert ("did not match" if outcome == "wrong-id" else "Link expired") in capsys.readouterr().err


def test_rename_requires_unambiguous_selection(service: Script, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(service, "rename", "docs", "project", "--to", "bad.name") == 1
    service.queue(PORTAL + "/accounts", {"accounts": [_account(), _account(connectionId="another")]}, method="GET")
    assert _run(service, "rename", "docs", "project", "--to", "new") == 1
    service.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    service.queue(PORTAL + "/accounts/doc-1", _account(alias="new"), method="PATCH")
    assert _run(service, "rename", "docs", "project", "--to", "new") == 0
    assert service.payloads[-1] == {"alias": "new"}
    assert "Renamed docs account project to new." in capsys.readouterr().out


def test_delete_retired_requires_a_name_and_confirmation(service: Script, monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    def accounts() -> None:
        service.queue(PORTAL + "/accounts", {"accounts": [_account(disabled=True)]}, method="GET")

    accounts()
    assert _run(service, "disconnect", "docs", "-y") == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    command = ["disconnect", "docs", "--alias", "project"]
    accounts()
    assert _run(service, *command) == 1
    assert "without confirmation" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", Terminal("no\n"))
    accounts()
    assert _run(service, *command) == 0
    assert "Nothing removed" in capsys.readouterr().out
    accounts()
    service.queue(PORTAL + "/accounts/doc-1", _account(status="removed"), method="DELETE")
    assert _run(service, *command, "--yes") == 0
    assert "Removed docs account project" in capsys.readouterr().out
