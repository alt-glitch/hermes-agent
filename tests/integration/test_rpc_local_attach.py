"""The local RPC control record, its health probe and its ticket all name one owner."""

import json
import threading
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.rpc.transport import daemon


@dataclass
class Control:
    home: Home
    url: str = ""
    reply: object = field(default_factory=lambda: {"ticket": "short-lived"})
    requests: list[str] = field(default_factory=list)
    before: Callable[[str], None] = lambda _: None
    redirect: bool = False

    @property
    def record(self) -> Path:
        return self.home.path / "rpc" / "endpoint.json"


@pytest.fixture
def control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Control]:
    owner = Control(Home.at(tmp_path))
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setattr(urllib.request, "_opener", None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            owner.requests.append(self.path)
            owner.before(self.path)
            if owner.redirect and self.path == "/api/ticket":
                self.send_response(302)
                self.send_header("Location", "/other")
            else:
                self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(owner.reply).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        owner.url = f"ws://127.0.0.1:{server.server_port}/"
        daemon.record(owner.home, owner.url, "synthetic-owner")
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield owner
        finally:
            server.shutdown()
            worker.join(5)


@pytest.mark.parametrize("field,value", [
    ("ws_url", None), ("ws_url", "ws://127.0.0.1:1/"), ("ws_url", "ws://example.invalid:1/"),
    ("http_origin", None), ("token", None), ("token", ""), ("token", "bad\nsynthetic-owner"),
])
def test_invalid_local_record_is_refused_before_network(control: Control, field: str, value: object) -> None:
    record = json.loads(control.record.read_text())
    if value is None:
        del record[field]
    else:
        record[field] = value
    control.record.write_text(json.dumps(record))
    result = daemon.attach(control.home, start=False)
    assert result["state"] == "inaccessible" and result["endpoint"] is None
    assert "synthetic-owner" not in json.dumps(result)
    assert not control.requests


@pytest.mark.parametrize("reply", [[], {"ticket": None}, {"ticket": ""}, {"ticket": "two words"},
                                   {"ticket": "synthetic-owner"}, {"ticket": "a" * 65536}])
def test_malformed_ticket_stays_private(control: Control, reply: object) -> None:
    control.reply = reply
    result = daemon.attach(control.home, start=False)
    assert result["state"] == "inaccessible" and result["reason_code"] == "ticket"
    assert "ticket" not in result and "synthetic-owner" not in json.dumps(result)


def test_local_attach_ignores_the_launchers_proxy_and_refuses_redirects(
    control: Control, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    result = daemon.attach(control.home, start=False)
    assert result["state"] == "ready" and result["ticket"] == "short-lived"
    assert "synthetic-owner" not in json.dumps(result)
    control.requests.clear()
    control.redirect = True
    assert daemon.attach(control.home, start=False)["state"] == "inaccessible"
    assert control.requests == ["/health", "/api/ticket"]


@pytest.mark.parametrize("during", ["/health", "/api/ticket"])
@pytest.mark.parametrize("handoff", [False, True])
def test_owner_change_never_returns_the_previous_ticket(control: Control, during: str, handoff: bool) -> None:
    def move(path: str) -> None:
        if path != during:
            return
        if handoff:
            folder = control.home.path / "profiles_run_elsewhere"
            folder.mkdir()
            (folder / "default.json").write_text("{}")
        else:
            daemon.record(control.home, control.url, "replacement-owner")

    control.before = move
    result = daemon.attach(control.home, start=False)
    assert result["state"] == "inaccessible" and "ticket" not in result
    assert "short-lived" not in json.dumps(result)
    assert control.requests == (["/health"] if during == "/health" else ["/health", "/api/ticket"])


def test_replacement_profile_with_the_same_record_is_a_different_owner(control: Control) -> None:
    def replace_profile(path: str) -> None:
        if path == "/health":
            root = control.home.path
            # Replace the profile directory without touching the test runner's parent.
            original = root / "profile"
            moved = root / "old-profile"
            original.rename(moved)
            original.mkdir()
            (original / "rpc").mkdir()
            (original / "rpc" / "endpoint.json").write_bytes((moved / "rpc" / "endpoint.json").read_bytes())

    profile = Home.at(control.home.path / "profile")
    profile.path.mkdir()
    daemon.record(profile, control.url, "synthetic-owner")
    control.before = replace_profile
    result = daemon.attach(profile, start=False)
    assert result["state"] == "inaccessible" and "ticket" not in result
    assert control.requests == ["/health"]
