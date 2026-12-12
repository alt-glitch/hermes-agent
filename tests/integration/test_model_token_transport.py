"""Synthetic OAuth endpoints, including an unrelated service reached by a redirect."""

import socket
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hermes.core.units import seconds
from hermes.model.credentials.login import free_tier
from hermes.model.credentials.login.flow import transport
from hermes.model.credentials.oauth import NotSent, TokenRequest, urllib_post


@contextmanager
def endpoint(redirect: str = "") -> Generator[tuple[str, list[tuple[str, str, bytes]]]]:
    calls: list[tuple[str, str, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls.append((self.command, self.headers.get(free_tier.SECRET_HEADER, ""), body))
            if redirect and not self.path.endswith("/done"):
                self.send_response(302)
                self.send_header("Location", redirect)
            else:
                self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"access_token":"synthetic"}')

        do_GET = do_POST

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("interactive", [False, True])
def test_anonymous_exchange_does_not_accept_a_reply_from_another_origin(interactive: bool) -> None:
    post = transport() if interactive else urllib_post
    with endpoint() as (other, redirected), endpoint(other) as (portal, calls):
        try:
            with pytest.raises(free_tier.Refused) as refusal:
                free_tier.exchange(post, portal, "anon_test", free_tier.Client("test"),
                                   {free_tier.SECRET_ENV: "synthetic-secret"})
            assert refusal.value.code == free_tier.SERVER_ERROR
        finally:
            assert len(calls) == 1
            assert calls[0][:2] == ("POST", "synthetic-secret") and b"anon_test" in calls[0][2]
            assert not redirected


@pytest.mark.parametrize("interactive", [False, True])
def test_refusal_at_a_redirect_cannot_mark_the_initial_refresh_unsent(interactive: bool) -> None:
    post = transport() if interactive else urllib_post
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        with endpoint(f"http://127.0.0.1:{unavailable.getsockname()[1]}") as (portal, calls):
            request = TokenRequest(portal, (), b"refresh_token=synthetic", seconds(3))
            try:
                result = post(request)
            except NotSent:
                pytest.fail("The endpoint already received the single-use refresh token")
            assert calls == [("POST", "", request.body)]
            assert result.status == 302


@pytest.mark.parametrize("interactive", [False, True])
def test_minimax_refresh_can_follow_only_a_local_redirect_without_forwarding_a_grant(interactive: bool) -> None:
    from hermes.model.credentials.login import minimax

    post = transport() if interactive else urllib_post

    def request(portal: str) -> TokenRequest:
        grant, = minimax.refresh_requests(minimax.SPEC, {"portal_base_url": portal}, "synthetic", "", seconds(3), post)
        return grant

    with endpoint("/done") as (portal, calls):
        grant = request(portal)
        assert post(grant).status == 200
        assert calls == [("POST", "", grant.body), ("GET", "", b"")]
    with endpoint() as (other, redirected), endpoint(other) as (portal, calls):
        grant = request(portal)
        assert post(grant).status == 302
        assert calls == [("POST", "", grant.body)]
        assert not redirected


@pytest.mark.parametrize("interactive", [False, True])
def test_a_directly_refused_connection_remains_safe_to_retry(interactive: bool) -> None:
    post = transport() if interactive else urllib_post
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{unavailable.getsockname()[1]}"
        with pytest.raises(NotSent):
            post(TokenRequest(url, (), b"synthetic", seconds(3)))


def test_a_forward_proxy_is_not_the_original_minimax_authority(monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.model.credentials.login import minimax

    with endpoint("/done") as (portal, direct), endpoint(portal + "/done") as (proxy, proxied):
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("no_proxy", "")
        grant, = minimax.refresh_requests(minimax.SPEC, {"portal_base_url": portal}, "synthetic", "", seconds(3),
                                          urllib_post)
        assert urllib_post(grant).status == 200
        assert proxied == [("POST", "", grant.body), ("GET", "", b"")]
        assert not direct
