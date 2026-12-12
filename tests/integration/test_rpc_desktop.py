"""Desktop operations belong to the authenticated socket which submitted the turn."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from typing import Any

import pytest

from hermes.core.home import Home
from hermes.model import Cancel
from hermes.rpc.assembly import start
from hermes.rpc.desktop import DesktopRequests
from hermes.rpc.server import Connection
from hermes.rpc.types import SessionId


def test_renderer_request_ownership_and_disconnect(tmp_path: Path) -> None:
    app = start(Home.at(tmp_path))
    inbox: Queue[str] = Queue()

    def connect(client: str, authenticated: bool, **advertised: Any) -> Connection:
        socket = Connection(send=inbox.put, authenticated_socket=authenticated)
        app.dispatcher.receive(socket, json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "hello",
            "params": {"protocol": 1, "client": client, **advertised},
        }))
        assert "result" in json.loads(inbox.get(timeout=2))
        return socket

    try:
        assert connect("desktop", False, desktop=["preview.read"]).desktop is None
        assert connect("desktop", True).desktop is None
        assert connect("web", True, desktop=["preview.read"]).desktop is None
        one = connect("desktop", True, desktop=["preview.read"])
        other = connect("desktop", True, desktop=["preview.read"])
        assert one.desktop
        ask = one.desktop.bind(SessionId("first"), Cancel())
        with pytest.raises(RuntimeError, match="support"):
            ask("preview.open", {})
        with ThreadPoolExecutor(2) as threads:
            pending = threads.submit(ask, "preview.read", {"start": 6})
            sent = json.loads(inbox.get(timeout=2))
            assert sent["params"] == {"session": "first", "args": {"start": 6}}
            assert sent["method"] == "preview.read"
            response = {"jsonrpc": "2.0", "id": sent["id"], "result": {"text": "forged"}}
            app.dispatcher.receive(other, json.dumps(response))
            app.dispatcher.receive(one, json.dumps({**response, "result": {"text": "page"}}))
            app.dispatcher.receive(one, json.dumps(response))
            assert pending.result(timeout=2) == {"text": "page"}
            next_request = threads.submit(ask, "preview.read", {})
            assert json.loads(inbox.get(timeout=2))["id"] != sent["id"]
            app.dispatcher.closed(one)
            with pytest.raises(RuntimeError, match="no longer connected"):
                next_request.result(timeout=2)
            with pytest.raises(RuntimeError, match="no longer connected"):
                ask("preview.read", {})
    finally:
        app.close()


def test_an_interrupted_tool_does_not_send_or_wait_and_errors_reach_the_tool() -> None:
    inbox: Queue[str] = Queue()
    endpoint = DesktopRequests(inbox.put, ("preview.open",), timeout=1)
    stop = Cancel()
    ask = endpoint.bind(SessionId("preview"), stop)
    with ThreadPoolExecutor(1) as threads:
        pending = threads.submit(ask, "preview.open", {})
        frame = json.loads(inbox.get(timeout=2))
        stop.set()
        with pytest.raises(RuntimeError, match="interrupted"):
            pending.result(timeout=2)
        endpoint.answer(frame["id"], {"result": {}})
        with pytest.raises(RuntimeError, match="interrupted"):
            ask("preview.open", {})
        assert inbox.empty()
        retry = endpoint.bind(SessionId("preview"), Cancel())
        pending = threads.submit(retry, "preview.open", {})
        endpoint.answer(json.loads(inbox.get(timeout=2))["id"], {"error": {"message": "Hidden pane"}})
        with pytest.raises(RuntimeError, match="Hidden pane"):
            pending.result(timeout=2)
    detached = DesktopRequests(inbox.put, ("preview.open",), timeout=0)
    with pytest.raises(TimeoutError, match="No reply"):
        detached.bind(SessionId("preview"), Cancel())("preview.open", {})
