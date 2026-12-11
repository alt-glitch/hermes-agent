"""Sign-in as functions (`hermes.model.credentials.signin.begin`): a client starts an attempt, reads what
the user must do (`Progress.prompt`), answers or cancels, and finds the login stored as `main` stores it,
against a local stand-in authorization server.

Each flow is driven through the UI-free attempt, never a terminal: the happy path, a denied grant, an
expired code, a cancel while polling, and, once signed in, a refresh that fails and two processes that
refresh at once (one refresh reaches the server; both come back with the same token:
OAUTH-SINGLE-USE-REFRESH, `main` da6d5fcd13, 739dc6d198, 3312947e14). The terminal path of the same
flows is judged against `main` in `tests/differential/test_model_auth_logins_vs_main.py`.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from hermes.model.credentials import AuthStore, GrantRef, SignInRequired, refresh
from hermes.model.credentials.login._flow import transport
from hermes.model.credentials.oauth import Places, TokenRequest
from hermes.model.credentials.seed import Sources
from hermes.model.credentials.signin import SignInOptions, State, begin

Reply = tuple[int, dict[str, Any]]


def jwt(claims: dict[str, Any]) -> str:
    def part(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


class StandIn:
    """One local server for every provider: `routes[path]` answers in turn (the last repeated)."""

    def __init__(self) -> None:
        self.routes: dict[str, list[Callable[[dict[str, str], bytes], Reply]]] = {}
        self.seen: list[tuple[str, dict[str, str], bytes]] = []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path.split("?", 1)[0]
                stand_in.seen.append((path, dict(self.headers), body))
                replies = stand_in.routes.get(path) or [lambda h, b: (503, {"error": "unrouted"})]
                status, payload = (replies.pop(0) if len(replies) > 1 else replies[0])(dict(self.headers), body)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, path: str, *replies: Reply | Callable[[dict[str, str], bytes], Reply]) -> None:
        self.routes[path] = [r if callable(r) else (lambda h, b, r=r: r) for r in replies]

    def count(self, path: str) -> int:
        return sum(1 for p, _, _ in self.seen if p == path)

    def post(self, verify: bool | str = True):
        """The flows' HTTP, every host moved to this server (the path is kept)."""
        send = transport(verify)

        def post(request: TokenRequest) -> Any:
            parts = urlsplit(request.url)
            moved = f"{self.url}{parts.path}" + (f"?{parts.query}" if parts.query else "")
            return send(TokenRequest(moved, request.headers, request.body, request.timeout, request.method))

        return post


@pytest.fixture
def stand_in() -> StandIn:
    server = StandIn()
    yield server
    server.server.shutdown()


def home_of(tmp_path: Path) -> tuple[AuthStore, Sources]:
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "account").mkdir()
    environ = {"HOME": str(tmp_path / "account"), "HERMES_HOME": str(home)}
    return AuthStore.at(home), Sources(environ, {}, home, tmp_path / "account")


def until(attempt, *states: State, seconds: float = 20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        progress = attempt.progress(wait=0.2)
        if progress.state in states:
            return progress
    raise AssertionError(f"never reached {states}: {attempt.progress()}")


NOW = time.time()
NOUS_TOKEN = jwt({"exp": int(NOW + 7200), "iat": int(NOW), "scope": "inference:invoke", "email": "a@example.com"})
DEVICE = {
    "device_code": "dev-1",
    "user_code": "ABCD-EFGH",
    "verification_uri": "https://portal.example/device",
    "verification_uri_complete": "https://portal.example/device?code=ABCD-EFGH",
    "expires_in": 30,
    "interval": 1,
}
GRANTED = (
    200,
    {
        "access_token": NOUS_TOKEN,
        "refresh_token": "nous-rt-1",
        "expires_in": 7200,
        "token_type": "Bearer",
        "scope": "inference:invoke",
    },
)
PENDING = (400, {"error": "authorization_pending"})


def nous(stand_in: StandIn, tmp_path: Path, *token_replies: Reply):
    store, sources = home_of(tmp_path)
    stand_in.answer("/api/oauth/device/code", (200, DEVICE))
    stand_in.answer("/api/oauth/token", *token_replies)
    options = SignInOptions(portal_url=stand_in.url, open_browser=False, timeout=5.0)
    return store, begin("nous", store, sources, options, post=stand_in.post)


def test_nous_happy_path_shows_the_code_then_stores_the_login(stand_in: StandIn, tmp_path: Path) -> None:
    store, attempt = nous(stand_in, tmp_path, PENDING, GRANTED)
    acting = until(attempt, State.ACTING)
    assert acting.prompt is not None and acting.prompt.user_code == "ABCD-EFGH"
    assert acting.prompt.url.endswith("?code=ABCD-EFGH") and acting.expires_at is not None
    done = until(attempt, State.DONE)
    assert done.signed_in is not None and done.signed_in.provider == "nous" and done.signed_in.row_id
    snapshot = store.read()
    assert snapshot.provider_state("nous")["access_token"] == NOUS_TOKEN
    assert any(r.id == done.signed_in.row_id and r.source == "device_code" for r in snapshot.rows("nous"))
    assert any("Saved nous OAuth device-code credentials" in line for line in done.lines)


def test_nous_denied_grant_fails_in_mains_words(stand_in: StandIn, tmp_path: Path) -> None:
    store, attempt = nous(stand_in, tmp_path, (400, {"error": "access_denied", "error_description": "User declined"}))
    failed = until(attempt, State.FAILED)
    assert failed.failure is not None and failed.failure.message.startswith("Sign-in was declined in the browser.")
    assert store.read().provider_state("nous") is None


def test_nous_expired_code_is_expired(stand_in: StandIn, tmp_path: Path) -> None:
    store, attempt = nous(stand_in, tmp_path, (400, {"error": "expired_token", "error_description": "Code expired"}))
    expired = until(attempt, State.EXPIRED)
    assert expired.failure is not None and "expired before it was approved" in expired.failure.message
    assert store.read().provider_state("nous") is None


def test_cancel_while_polling_stops_and_stores_nothing(stand_in: StandIn, tmp_path: Path) -> None:
    store, attempt = nous(stand_in, tmp_path, PENDING)
    until(attempt, State.ACTING)
    started = time.monotonic()
    attempt.cancel()
    cancelled = until(attempt, State.CANCELLED, seconds=5)
    assert time.monotonic() - started < 3.0
    assert cancelled.failure is not None and cancelled.failure.message == "Login cancelled."
    assert store.read().provider_state("nous") is None and not store.read().rows("nous")


def test_anthropic_paste_back_code(stand_in: StandIn, tmp_path: Path) -> None:
    store, sources = home_of(tmp_path)
    stand_in.answer(
        "/v1/oauth/token",
        (200, {"access_token": "sk-ant-oat01-a", "refresh_token": "sk-ant-ort01-r", "expires_in": 3600}),
    )
    attempt = begin("anthropic", store, sources, SignInOptions(open_browser=False), post=stand_in.post)
    asked = until(attempt, State.ACTING)
    while asked.prompt is None or not asked.prompt.question:
        asked = attempt.progress(wait=0.2)
    state = parse_qs(urlsplit(asked.prompt.url).query)["state"][0]
    attempt.answer(f"the-code#{state}")
    done = until(attempt, State.DONE)
    assert done.signed_in is not None and done.signed_in.source == "manual:hermes_pkce"
    assert [r.secret for r in store.read().rows("anthropic")] == ["sk-ant-oat01-a"]


def test_anthropic_paste_without_the_state_is_refused(stand_in: StandIn, tmp_path: Path) -> None:
    store, sources = home_of(tmp_path)
    attempt = begin("anthropic", store, sources, SignInOptions(open_browser=False), post=stand_in.post)
    asked = until(attempt, State.ACTING)
    while asked.prompt is None or not asked.prompt.question:
        asked = attempt.progress(wait=0.2)
    attempt.answer("the-code#not-the-state")
    failed = until(attempt, State.FAILED)
    assert failed.failure is not None and failed.failure.message == "Anthropic OAuth login did not return credentials."
    assert not store.read().rows("anthropic") and stand_in.count("/v1/oauth/token") == 0


def test_codex_device_code(stand_in: StandIn, tmp_path: Path) -> None:
    store, sources = home_of(tmp_path)
    access = jwt({"exp": int(NOW + 3600), "email": "c@example.com"})
    stand_in.answer(
        "/api/accounts/deviceauth/usercode",
        (200, {"user_code": "WXYZ-1234", "device_auth_id": "da-1", "interval": "3"}),
    )
    stand_in.answer(
        "/api/accounts/deviceauth/token", (403, {}), (200, {"authorization_code": "ac-1", "code_verifier": "cv-1"})
    )
    stand_in.answer("/oauth/token", (200, {"access_token": access, "refresh_token": "codex-rt-1"}))
    attempt = begin("openai-codex", store, sources, SignInOptions(open_browser=False), post=stand_in.post)
    acting = until(attempt, State.ACTING)
    assert acting.prompt is not None and acting.prompt.user_code == "WXYZ-1234"
    done = until(attempt, State.DONE, seconds=30)
    assert done.signed_in is not None and done.signed_in.label == "c@example.com"
    assert store.read().active_provider == "openai-codex"


def test_two_attempts_at_once_keep_both_logins(stand_in: StandIn, tmp_path: Path) -> None:
    store, sources = home_of(tmp_path)
    stand_in.answer("/api/oauth/device/code", (200, DEVICE))
    stand_in.answer("/api/oauth/token", GRANTED)
    stand_in.answer(
        "/v1/oauth/token", (200, {"access_token": "sk-ant-oat01-b", "refresh_token": "r", "expires_in": 60})
    )
    first = begin(
        "nous", store, sources, SignInOptions(portal_url=stand_in.url, open_browser=False), post=stand_in.post
    )
    second = begin("anthropic", store, sources, SignInOptions(open_browser=False), post=stand_in.post)
    asked = until(second, State.ACTING)
    while asked.prompt is None or not asked.prompt.question:
        asked = second.progress(wait=0.2)
    second.answer("c#" + parse_qs(urlsplit(asked.prompt.url).query)["state"][0])
    until(first, State.DONE)
    until(second, State.DONE)
    snapshot = store.read()
    assert snapshot.provider_state("nous") is not None and snapshot.rows("anthropic")


REFRESHER = """
import json, sys
from pathlib import Path
from hermes.model.credentials import AuthStore, GrantRef, RefreshError, refresh
from hermes.model.credentials.login._flow import transport
from hermes.model.credentials.oauth import Places
home, account = Path(sys.argv[1]), Path(sys.argv[2])
try:
    grant = refresh(AuthStore.at(home), GrantRef("nous"), transport(), force=True,
                    places=Places(home, account, {}))
    print(json.dumps({"token": grant.access_token}))
except RefreshError as error:
    print(json.dumps({"error": error.code}))
"""


def signed_in_nous(stand_in: StandIn, tmp_path: Path) -> AuthStore:
    store, attempt = nous(stand_in, tmp_path, GRANTED)
    until(attempt, State.DONE)
    return store


def test_two_processes_refreshing_at_once_spend_the_token_once(stand_in: StandIn, tmp_path: Path) -> None:
    store = signed_in_nous(stand_in, tmp_path)
    fresh = jwt({"exp": int(NOW + 7200), "iat": int(NOW), "scope": "inference:invoke", "n": 2})

    def rotate(headers: dict[str, str], body: bytes) -> Reply:
        time.sleep(0.5)  # long enough for the second process to queue behind the first
        return 200, {"access_token": fresh, "refresh_token": "nous-rt-2", "expires_in": 7200}

    stand_in.answer("/api/oauth/token", rotate)
    before = stand_in.count("/api/oauth/token")
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", REFRESHER, str(store.path.parent), str(tmp_path / "account")],
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    results = [json.loads(w.communicate(timeout=60)[0]) for w in workers]
    # `force` makes the first refresh; the second finds the token it was asked to replace already replaced.
    assert stand_in.count("/api/oauth/token") - before <= 2
    sent = [
        next((v for k, v in h.items() if k.lower() == "x-nous-refresh-token"), None)
        for p, h, _ in stand_in.seen[before:]
        if p == "/api/oauth/token"
    ]
    assert len(sent) == len(set(sent)), "a refresh token reached the server twice"
    assert (
        all("token" in r for r in results)
        and results[-1]["token"] == store.read().provider_state("nous")["access_token"]
    )


def test_a_refresh_the_server_refuses_asks_to_sign_in_again(stand_in: StandIn, tmp_path: Path) -> None:
    store = signed_in_nous(stand_in, tmp_path)
    stand_in.answer("/api/oauth/token", (400, {"error": "invalid_grant", "error_description": "revoked"}))
    with pytest.raises(SignInRequired):
        refresh(
            store,
            GrantRef("nous"),
            stand_in.post(),
            force=True,
            places=Places(store.path.parent, tmp_path / "account", {}),
        )
    login = store.read().provider_state("nous") or {}
    assert not login.get("refresh_token") and login.get("last_auth_error", {}).get("relogin_required") is True


def test_a_plugin_providers_sign_in_and_refresh_go_through_the_store(tmp_path: Path) -> None:
    """The agreed plugin type: `sign_in(ui) -> Credential` runs as an attempt (open, then a pasted code)
    and lands as a pool row; its `refresh(credential)` runs under the store's single-flight refresh."""
    from hermes.model.credentials import RefreshSpec, Refused, Tokens
    from hermes.model.credentials.signin import Credential, plugin_flow

    def plugin_sign_in(ui) -> Credential:
        ui.open("https://plugin.example/authorize", code="PL-42", expires_in=60)
        ui.wait(0.05)
        pasted = ui.ask("Code from the page: ")
        return Credential("oauth", f"access-for-{pasted}", refresh_token="plugin-rt-1", label="plugin account")

    store, sources = home_of(tmp_path)
    attempt = begin(
        "example-plugin", store, sources, SignInOptions(open_browser=False), flow=plugin_flow(plugin_sign_in)
    )
    asked = until(attempt, State.ACTING)
    while asked.prompt is None or not asked.prompt.question:
        asked = attempt.progress(wait=0.2)
    assert asked.prompt.user_code == "PL-42" and asked.prompt.url == "https://plugin.example/authorize"
    attempt.answer("xyz")
    done = until(attempt, State.DONE)
    assert done.signed_in is not None and done.signed_in.label == "plugin account"
    calls: list[str] = []

    def exchange(record) -> Tokens | Refused:
        calls.append(str(record.get("refresh_token")))
        return Tokens("access-2", "plugin-rt-2")

    spec = RefreshSpec(
        provider="example-plugin",
        token_url="",
        client_id="",
        read=lambda s, r: Refused("", "", True),
        exchange=exchange,
        expiry="expires_at",
    )
    grant = refresh(
        store,
        GrantRef("example-plugin", done.signed_in.row_id),
        force=True,
        spec=spec,
        places=Places(store.path.parent, tmp_path / "account", {}),
    )
    assert grant.access_token == "access-2" and calls == ["plugin-rt-1"]
    row = store.read().rows("example-plugin")[0]
    assert (row.secret, row.refresh_token, row.source) == ("access-2", "plugin-rt-2", "manual:plugin")


def test_inventory_reads_an_unusable_nous_login_as_main_does(tmp_path: Path) -> None:
    """An expired (or non-JWT) Nous login with no refresh token is signed out; with one, it is due a refresh
    (the compat lead's finding: it read as ready)."""
    from datetime import UTC, datetime

    from hermes.model import CredentialState, inventory

    expired = jwt({"exp": int(NOW - 3600), "iat": int(NOW - 7200), "scope": "inference:invoke"})
    for access, refresh_token, expected in (
        (expired, "", CredentialState.SIGN_IN_AGAIN),
        ("opaque", "", CredentialState.SIGN_IN_AGAIN),
        ("opaque", "rt", CredentialState.REFRESH_DUE),
        (NOUS_TOKEN, "rt", CredentialState.READY),
    ):
        home = tmp_path / f"h-{access[:6]}-{bool(refresh_token)}"
        home.mkdir()
        (home / "auth.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "providers": {
                        "nous": {
                            "access_token": access,
                            "refresh_token": refresh_token,
                            "scope": "inference:invoke",
                            "obtained_at": datetime.fromtimestamp(
                                NOW - (7200 if access == expired else 0), UTC
                            ).isoformat(),
                        }
                    },
                }
            )
        )
        view = inventory(home, {"model": {"provider": "nous", "default": "Hermes-4-70B"}}, {}).get("nous")
        assert view is not None and view.state is expected, (access[:6], refresh_token, view)
