"""The desktop's MCP browser sign-in held by id (main's mcp.servers.oauth.start/poll/cancel,
tui_gateway/mcp_oauth_sessions.py): polled to approved, a refusal and a cancel come back with their reason, one
sign-in per server at a time, and an unknown or foreign id is an error outcome, never a hang."""

import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client
from tests.integration.test_tools_mcp_manage import oauth_world as oauth_world


@pytest.fixture
def backend(tmp_path: Path) -> Iterator[Client]:
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


def _locked(backend: Client, url: str) -> dict[str, Any]:
    revision = backend.ok("mcp.list")["revision"]
    assert backend.ok("mcp.add", {"name": "locked", "revision": revision, "url": url, "oauth": True})["ok"]
    return {"name": "locked", "revision": backend.ok("mcp.list")["revision"]}


def _locked_ref(backend: Client) -> dict[str, Any]:
    return {"name": "locked", "revision": backend.ok("mcp.list")["revision"]}


def _callback(link: str) -> tuple[str, str]:
    """The loopback redirect and state the browser would come back to."""
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).query))
    return query["redirect_uri"], query["state"]


def _poll(backend: Client, session: str, name: str = "locked") -> dict[str, Any]:
    return backend.ok("mcp.login.poll", {"name": name, "session": session})


def test_a_sign_in_is_pending_until_the_browser_comes_back_then_approved(backend: Client, oauth_world: Any) -> None:
    _, url = oauth_world
    started = backend.ok("mcp.login", _locked(backend, url))
    assert started["session"] and _poll(backend, started["session"]) == {"status": "pending", "error": ""}
    # A second start for the same server while the first waits is refused, not a second listener.
    assert backend.fails("mcp.login", _locked_ref(backend)) == "conflict"
    urllib.request.urlopen(started["url"], timeout=10).read()        # the person's browser
    done = backend.until("mcp.login.poll", lambda row: row["status"] != "pending",
                         {"name": "locked", "session": started["session"]})
    assert done == {"status": "approved", "error": ""}
    assert backend.ok("mcp.list")["servers"][0]["signed_in"]


def test_a_refused_sign_in_comes_back_with_the_reason(backend: Client, oauth_world: Any) -> None:
    _, url = oauth_world
    started = backend.ok("mcp.login", _locked(backend, url))
    redirect, state = _callback(started["url"])
    query = urllib.parse.urlencode({"error": "access_denied", "error_description": "The user said no", "state": state})
    with pytest.raises(urllib.error.HTTPError):  # the listener answers 400 to a refusal
        urllib.request.urlopen(f"{redirect}?{query}", timeout=10).read()
    done = backend.until("mcp.login.poll", lambda row: row["status"] != "pending",
                         {"name": "locked", "session": started["session"]})
    assert done == {"status": "error", "error": "The user said no"}
    assert not backend.ok("mcp.list")["servers"][0]["signed_in"]


def test_cancel_closes_the_listener_and_frees_the_server_for_a_new_sign_in(backend: Client, oauth_world: Any) -> None:
    _, url = oauth_world
    started = backend.ok("mcp.login", _locked(backend, url))
    redirect, state = _callback(started["url"])
    cancelled = backend.ok("mcp.login.cancel", {"name": "locked", "session": started["session"]})
    assert cancelled == {"status": "error", "error": "OAuth cancelled by user"}
    assert _poll(backend, started["session"]) == cancelled
    # The browser coming back late finds nobody listening, and no token is written.
    with pytest.raises(urllib.error.URLError):  # refused: the listener is gone
        urllib.request.urlopen(f"{redirect}?code=late&state={state}", timeout=5).read()
    assert not backend.ok("mcp.list")["servers"][0]["signed_in"]
    again = backend.ok("mcp.login", _locked_ref(backend))
    assert again["session"] != started["session"]
    assert backend.ok("mcp.login.cancel", {"name": "locked", "session": again["session"]})["status"] == "error"


def test_an_unknown_or_foreign_session_is_an_error_outcome(backend: Client, oauth_world: Any) -> None:
    _, url = oauth_world
    started = backend.ok("mcp.login", _locked(backend, url))
    assert _poll(backend, "no-such-session") == {"status": "error", "error": "OAuth session not found or expired"}
    assert _poll(backend, started["session"], "other") == {"status": "error",
                                                           "error": "server name mismatch for session"}
    assert backend.ok("mcp.login.cancel", {"name": "other", "session": started["session"]})["status"] == "error"
    assert _poll(backend, started["session"])["status"] == "pending"   # a foreign cancel changed nothing
    backend.ok("mcp.login.cancel", {"name": "locked", "session": started["session"]})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _where_the_browser_lands(link: str) -> dict[str, str]:
    """The person approves in their browser; the authorization server sends it to the client's own loopback."""
    try:
        urllib.request.build_opener(_NoRedirect).open(link, timeout=10).read()
    except urllib.error.HTTPError as moved:
        assert moved.code == 302
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(moved.headers["Location"]).query))
    raise AssertionError("the authorization server did not redirect")


def test_a_remote_backend_signs_in_through_the_clients_own_redirect(backend: Client, oauth_world: Any) -> None:
    """main's client_redirect_uri + oauth.callback: a backend the browser cannot reach opens no listener; the
    client catches the redirect on its own loopback and relays it, state checked, once."""
    _, url = oauth_world
    ref = _locked(backend, url)
    for bad in ("https://127.0.0.1:9/callback", "http://example.org:9/callback", "http://127.0.0.1/callback",
                "http://user@127.0.0.1:9/callback"):
        assert backend.fails("mcp.login", {**ref, "client_redirect_uri": bad}) == "invalid_params"
    started = backend.ok("mcp.login", {**_locked_ref(backend), "client_redirect_uri": "http://localhost:47011"})
    redirect, state = _callback(started["url"])
    assert redirect == "http://localhost:47011/callback"   # the client's, not a port opened here
    landed = _where_the_browser_lands(started["url"])
    relay = {"name": "locked", "session": started["session"]}
    wrong = backend.ok("mcp.login.callback", {**relay, "code": landed["code"], "state": state + "x"})
    assert wrong == {"status": "error", "error": "OAuth callback state mismatch"}
    assert _poll(backend, started["session"])["status"] == "pending"   # a forged answer does not end it
    backend.ok("mcp.login.callback", {**relay, "code": landed["code"], "state": landed["state"]})
    done = backend.until("mcp.login.poll", lambda row: row["status"] != "pending", relay)
    assert done == {"status": "approved", "error": ""}
    assert backend.ok("mcp.list")["servers"][0]["signed_in"]
    again = backend.ok("mcp.login.callback", {**relay, "code": landed["code"], "state": landed["state"]})
    assert again == {"status": "error", "error": "OAuth callback already received"}
    other = backend.ok("mcp.login.callback", {"name": "other", "session": started["session"], "state": state})
    assert other["status"] == "error"
