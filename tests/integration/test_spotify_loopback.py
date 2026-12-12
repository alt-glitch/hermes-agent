"""Spotify's redirect must finish its reply before the CLI can exit."""

import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from plugins.spotify.loopback import Listener
from tests.integration.test_plugins_spotify import free_port


@pytest.mark.parametrize("query", ["code=one", "error=access_denied"])
def test_first_callback_finishes_its_page_before_waking_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, query: str,
) -> None:
    port = free_port()
    listener = Listener(f"http://127.0.0.1:{port}/callback", tmp_path)
    release = threading.Event()

    def pause_before_body(handler: BaseHTTPRequestHandler) -> None:
        BaseHTTPRequestHandler.end_headers(handler)
        if "state=forged" in handler.path:
            assert release.wait(10)

    monkeypatch.setattr(listener.server.RequestHandlerClass, "end_headers", pause_before_body)
    first = HTTPConnection("127.0.0.1", port, timeout=5)
    second = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        first.request("GET", f"/callback?{query}&state=forged")
        with first.getresponse() as response:
            assert response.status == 200
            assert not listener.done.is_set()
            second.request("GET", "/callback?code=two&state=later")
            with second.getresponse() as duplicate:
                assert duplicate.read()
            assert not listener.done.is_set()
            release.set()
            page = response.read()
            assert len(page) == int(response.getheader("Content-Length") or "0")
            assert b"</html>" in page
        assert listener.done.wait(5)
        assert listener.result["state"] == "forged"
        assert listener.result["code"] == ("one" if query.startswith("code") else None)
        assert listener.result["error"] == ("access_denied" if query.startswith("error") else None)
    finally:
        release.set()
        first.close()
        second.close()
        listener.close()


def test_closed_redirect_tab_does_not_strand_the_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    port = free_port()
    listener = Listener(f"http://127.0.0.1:{port}/callback", tmp_path)

    def closed_tab(handler: BaseHTTPRequestHandler) -> None:
        BaseHTTPRequestHandler.end_headers(handler)
        raise ConnectionResetError

    monkeypatch.setattr(listener.server.RequestHandlerClass, "end_headers", closed_tab)
    browser = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        browser.request("GET", "/callback?code=one&state=first")
        with browser.getresponse() as response:
            assert response.status == 200
        assert listener.done.wait(5)
        assert listener.result["code"] == "one" and listener.result["state"] == "first"
    finally:
        browser.close()
        listener.close()
