"""A browser whose DevTools socket fails mid-call is a network error, not a crash.

Found when Chromium segfaulted right after it opened DevTools on a copied profile: `hermes browser export-signins
--json` printed a traceback (websockets' InvalidMessage / ConnectionClosedError escaped `cdp.call_once`), where
`main` answers `{"status": "error", "error": "could not read cookies from the real-profile browser: ..."}`. Two
stand-in endpoints on loopback: one that accepts the TCP connection and closes it before any HTTP answer, one that
completes the WebSocket handshake and closes without answering the command.
"""

import socket
import threading
from collections.abc import Iterator

import pytest
from websockets.sync.server import ServerConnection, serve

from hermes.tools.browser import cdp
from hermes.tools.browser.real_profile import live_cookies


@pytest.fixture
def silent_tcp() -> Iterator[str]:
    listener = socket.create_server(("127.0.0.1", 0))

    def accept() -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            conn.close()

    acceptor = threading.Thread(target=accept, daemon=True)
    acceptor.start()
    yield f"ws://127.0.0.1:{listener.getsockname()[1]}/devtools/browser/x"
    listener.shutdown(socket.SHUT_RDWR)   # wakes the blocked accept(); close alone does not
    listener.close()
    acceptor.join(timeout=5)
    assert not acceptor.is_alive()


@pytest.fixture
def hangs_up() -> Iterator[str]:
    def handler(connection: ServerConnection) -> None:
        connection.recv()
        connection.socket.shutdown(socket.SHUT_RDWR)   # no close frame: the browser died

    with serve(handler, "127.0.0.1", 0) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        yield f"ws://127.0.0.1:{server.socket.getsockname()[1]}/devtools/browser/x"
        server.shutdown()
    serving.join(timeout=5)
    assert not serving.is_alive()


@pytest.mark.parametrize("endpoint", ["silent_tcp", "hangs_up"])
def test_a_failing_devtools_socket_is_a_network_error(endpoint: str, request: pytest.FixtureRequest) -> None:
    url = request.getfixturevalue(endpoint)
    with pytest.raises(OSError) as raised:
        cdp.call_once(url, "Storage.getCookies", {}, None, 5.0, {})
    assert isinstance(raised.value, cdp.Disconnected)
    # The real-profile check of a freshly started copy treats it as "cannot be asked", not as a crash.
    assert live_cookies(url, {}) is None
