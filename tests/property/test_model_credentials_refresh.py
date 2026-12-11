"""OAUTH-SINGLE-USE-REFRESH: a rotating refresh token reaches the token endpoint at most once, a
committed rotation is never replaced by an older pair, and a crash between the POST and the commit
leaves "sign in again", never a spent pair served as live (formal/oauth_refresh, OAuthRefreshNew.tla:
AtMostOnePost, NoSpentPairServed, CommittedRotationKept).

Real worker processes share one temp `HERMES_HOME` and refresh one grant against a local stand-in
token endpoint that accepts each refresh token once (a reuse gets a 401, and is counted). Every
provider's `RefreshSpec` is exercised, in each place a grant lives: a login's pair (Codex under
`tokens`, Nous flat with the token in a header, MiniMax flat with its `oauth` mirror row), a row's own
pair (an added Anthropic PKCE login, an added xAI login that finds its endpoint by discovery), and a
file a row stands for (Claude Code's credentials, the Qwen CLI's). Hypothesis generates the grant, the
workers (2 to 4), whether each
forces a refresh, where each is SIGKILLed (after the intent write but before the request leaves, or
after the endpoint answered but before the commit), whether they run at once or one after another,
and a transient endpoint fault (429, 500) on the first request. A thread polls `auth.json` the whole
time. Afterwards one more refresh runs, then:

- no refresh token was POSTed twice;
- every pair the poller saw on disk is a generation no older than the one before it, and the
  `device_code` mirror always equals the login (one atomic write);
- if any worker was killed holding an intent, the login says sign in again; otherwise it holds the
  pair the endpoint accepts now.

The `@example` is the reproduced counterexample on `main` (formal/oauth_refresh/README.md, "Replay
on the real old code"): A's chat path POSTs rt-0, the endpoint rotates, A dies before saving; B then
refreshed with the rt-0 still on disk and got `refresh_token_reused`.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.model.credentials import (
    SPECS,
    AuthStore,
    GrantRef,
    GrantState,
    Places,
    Post,
    RefreshUnavailable,
    SignInRequired,
    grant,
    refresh,
)

CODEX = GrantRef("openai-codex")


def jwt(exp: float, generation: int = 0) -> str:
    def part(obj: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    claims = {"exp": int(exp), "gen": generation, "scope": "inference:invoke cloud_agents:manage"}
    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


class TokenServer:
    """auth.openai.com's token endpoint, single-use: each refresh token is accepted once."""

    def __init__(self) -> None:
        self.live, self.generation, self.posts = "rt-0", 0, Counter[str]()
        self.faults: list[int] = []
        self.lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # xAI's discovery document
                self.reply(200, {"authorization_endpoint": "https://auth.x.ai/oauth2/auth",
                                 "token_endpoint": "https://auth.x.ai/oauth2/token"})

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                try:
                    sent = json.loads(body).get("refresh_token", "")
                except ValueError:
                    sent = parse_qs(body).get("refresh_token", [""])[0]
                status, reply = server.answer(self.headers.get("x-nous-refresh-token") or sent)
                self.reply(status, reply)

            def reply(self, status: int, reply: dict[str, object]) -> None:
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/oauth/token"

    def answer(self, token: str) -> tuple[int, dict[str, object]]:
        with self.lock:
            if self.faults:
                return self.faults.pop(0), {"error": {"code": "server_busy", "message": "try later"}}
            self.posts[token] += 1
            if token != self.live:
                return 401, {"error": {"code": "refresh_token_reused", "message": "already used"}}
            self.generation += 1
            self.live = f"rt-{self.generation}"
            return 200, {"access_token": jwt(time.time() + 7200, self.generation), "refresh_token": self.live,
                         "expires_in": 7200, "expired_in": 7200, "status": "success",
                         "scope": "inference:invoke cloud_agents:manage"}

    @contextmanager
    def running(self) -> Iterator[TokenServer]:
        thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.http.shutdown()
            self.http.server_close()


HTTP_POST = """
import urllib.error, urllib.request
from hermes.model.credentials import TokenReply
def http_post(url):
    def post(request):
        outgoing = urllib.request.Request(url, data=request.body or None, headers=dict(request.headers),
                                          method=request.method)
        try:
            with urllib.request.urlopen(outgoing, timeout=10) as reply:
                return TokenReply(reply.status, reply.read())
        except urllib.error.HTTPError as error:
            return TokenReply(error.code, error.read())
    return post
"""


def http_post(url: str) -> Post:
    """A `Post` bound to the stand-in (the same code the workers run)."""
    scope: dict[str, Any] = {}
    exec(HTTP_POST, scope)
    return scope["http_post"](url)


WORKER = HTTP_POST + """
import json, os, signal, sys
from pathlib import Path
from hermes.model.credentials import AuthStore, GrantRef, Places, RefreshUnavailable, SignInRequired, refresh
home, url, plan, ref = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), GrantRef(*json.loads(sys.argv[4]))
places = Places(Path(home), Path(home).parent / "user", {})
send = http_post(url)
def post(request):
    if request.method == "GET":  # finding the endpoint (xAI discovery) spends nothing: no kill here
        return send(request)
    if plan["die"] == "before_post":
        os.kill(os.getpid(), signal.SIGKILL)
    reply = send(request)
    if plan["die"] == "after_post":
        os.kill(os.getpid(), signal.SIGKILL)
    return reply
try:
    refresh(AuthStore.at(home), ref, post, force=plan["force"], places=places)
    print("ok")
except SignInRequired:
    print("sign_in_again")
except RefreshUnavailable:
    print("unavailable")
"""


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def mirror(row_id: str, source: str, token: str) -> dict[str, object]:
    return {"id": row_id, "label": "me", "auth_type": "oauth", "priority": 0, "source": source,
            "access_token": token, "refresh_token": "rt-0"}


def seed_home(home: Path, shape: str = "codex") -> GrantRef:
    """One grant of *shape*, due for refresh, holding refresh token `rt-0`."""
    expired = jwt(time.time() - 60)
    home.mkdir(parents=True)
    user = home.parent / "user"
    pool: dict[str, object] = {}
    logins: dict[str, object] = {}
    ref = GrantRef(SHAPES[shape])
    if shape == "codex":
        logins["openai-codex"] = {"tokens": {"access_token": expired, "refresh_token": "rt-0"}, "auth_mode": "chatgpt"}
        pool["openai-codex"] = [mirror("dc0001", "device_code", expired)]
    elif shape == "nous":
        logins["nous"] = {"access_token": expired, "refresh_token": "rt-0", "client_id": "hermes-cli",
                          "scope": "inference:invoke", "portal_base_url": "https://portal.nousresearch.com"}
        pool["nous"] = [mirror("dc0001", "device_code", expired)]
    elif shape == "minimax":
        logins["minimax-oauth"] = {"access_token": "mm-old", "refresh_token": "rt-0", "client_id": "c",
                                   "portal_base_url": "https://api.minimax.io",
                                   "expires_at": "2020-01-01T00:00:00+00:00"}
        pool["minimax-oauth"] = [mirror("dc0001", "oauth", "mm-old")]
    elif shape in ("anthropic", "xai"):
        provider = SHAPES[shape]
        row = mirror("ab0001", "manual:hermes_pkce" if shape == "anthropic" else "manual:device_code", expired)
        pool[provider] = [{**row, "expires_at_ms": 1000}]
        ref = GrantRef(provider, "ab0001")
    elif shape == "claude":
        write(user / ".claude" / ".credentials.json", {"claudeAiOauth": {
            "accessToken": "sk-ant-oat01-old", "refreshToken": "rt-0", "expiresAt": 1000}})
        pool["anthropic"] = [{"id": "cc0001", "label": "claude_code", "auth_type": "oauth", "priority": 0,
                              "source": "claude_code"}]
        ref = GrantRef("anthropic", "cc0001")
    elif shape == "qwen":
        write(user / ".qwen" / "oauth_creds.json", {"access_token": "q-old", "refresh_token": "rt-0",
                                                    "expiry_date": 1000})
        pool["qwen-oauth"] = [{"id": "qq0001", "label": "qwen", "auth_type": "oauth", "priority": 0,
                               "source": "qwen-cli"}]
        ref = GrantRef("qwen-oauth", "qq0001")
    write(home / "auth.json", {"version": 1, "providers": logins, "credential_pool": pool})
    return ref


# Each shape and the provider whose spec it exercises; every spec appears at least once.
SHAPES = {"codex": "openai-codex", "nous": "nous", "minimax": "minimax-oauth", "anthropic": "anthropic",
          "xai": "xai-oauth", "claude": "anthropic", "qwen": "qwen-oauth"}
assert set(SHAPES.values()) == set(SPECS)


def places_of(home: Path) -> Places:
    return Places(home, home.parent / "user", {})


def watch(path: Path, ref: GrantRef, stop: threading.Event, seen: list[tuple[int, int]]) -> None:
    """Record (login generation, mirror generation) of every readable state of the file, for a login
    with a mirror row."""
    while not stop.is_set():
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        state = data["providers"].get(ref.provider, {})
        login = (state.get("tokens") or state).get("refresh_token")
        rows = data["credential_pool"].get(ref.provider) or [{}]
        held = rows[0].get("refresh_token")
        if login and held and rows[0].get("last_status") != "dead":
            seen.append((int(login[3:]), int(held[3:])))
        time.sleep(0.002)


plans = st.lists(st.fixed_dictionaries({"die": st.sampled_from([None, None, "before_post", "after_post"]),
                                        "force": st.booleans()}), min_size=2, max_size=4)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(shape=st.sampled_from(sorted(SHAPES)), workers=plans, together=st.booleans(),
       fault=st.sampled_from([None, None, 429, 500]))
@example(shape="codex", workers=[{"die": "after_post", "force": False}, {"die": None, "force": False}],
         together=False, fault=None)
def test_refresh_token_is_spent_at_most_once(shape: str, workers: list[dict[str, object]], together: bool,
                                            fault: int | None) -> None:
    with tempfile.TemporaryDirectory() as scratch, TokenServer().running() as server:
        home = Path(scratch) / "home"
        ref = seed_home(home, shape)
        server.faults = [fault] if fault else []
        stop, seen = threading.Event(), []
        poller = threading.Thread(target=watch, args=(home / "auth.json", ref, stop, seen))
        poller.start()
        argv = [[sys.executable, "-c", WORKER, str(home), server.url, json.dumps(plan),
                 json.dumps([ref.provider, ref.row_id])] for plan in workers]
        codes: list[int] = []
        if together:
            running = [subprocess.Popen(a, stdout=subprocess.DEVNULL) for a in argv]
            codes = [p.wait(60) for p in running]
        else:
            codes = [subprocess.run(a, stdout=subprocess.DEVNULL, timeout=60, check=False).returncode for a in argv]
        with suppress(SignInRequired, RefreshUnavailable):
            refresh(AuthStore.at(home), ref, http_post(server.url), places=places_of(home))
        stop.set()
        poller.join()
        final = grant(AuthStore.at(home).read(), ref, places_of(home))

    assert max(server.posts.values(), default=0) <= 1, f"a refresh token was POSTed twice: {server.posts}"
    assert all(login == held for login, held in seen), "the mirror row diverged from the login"
    assert [g for g, _ in seen] == sorted(g for g, _ in seen), f"an older pair replaced a newer one: {seen}"
    assert final is not None
    if any(code == -9 for code in codes):
        assert final.state(time.time(), 120) is GrantState.SIGN_IN_AGAIN
        assert ref.row_id is not None or not final.refresh_token  # an added login keeps its pair, dead
    else:
        assert final.refresh_token == server.live
        assert final.state(time.time(), 120) is GrantState.LIVE


def test_anthropic_refresh_tries_the_next_endpoint_after_a_network_failure(tmp_path: Path) -> None:
    """`main` (`_post_oauth_token`) moves to Anthropic's second token endpoint on any failure but a
    refusal; only a failure at the last endpoint leaves the login unconfirmed."""
    from hermes.model.credentials import TokenReply

    home = tmp_path / "home"
    ref = seed_home(home, "anthropic")
    sent: list[str] = []

    def post(request: Any) -> Any:
        sent.append(request.url)
        if len(sent) == 1:
            raise TimeoutError("timed out")
        return TokenReply(200, json.dumps({"access_token": "sk-ant-oat01-new", "refresh_token": "rt-1",
                                           "expires_in": 3600}).encode())

    fresh = refresh(AuthStore.at(home), ref, post, places=places_of(home))
    assert sent == ["https://platform.claude.com/v1/oauth/token", "https://console.anthropic.com/v1/oauth/token"]
    assert fresh.access_token == "sk-ant-oat01-new" and fresh.refresh_token == "rt-1"
