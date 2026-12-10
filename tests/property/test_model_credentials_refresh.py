"""OAUTH-SINGLE-USE-REFRESH: a rotating refresh token reaches the token endpoint at most once, a
committed rotation is never replaced by an older pair, and a crash between the POST and the commit
leaves "sign in again", never a spent pair served as live (formal/oauth_refresh, OAuthRefreshNew.tla:
AtMostOnePost, NoSpentPairServed, CommittedRotationKept).

Real worker processes share one temp `HERMES_HOME` and refresh the Codex login against a local
stand-in for auth.openai.com that accepts each refresh token once (a reuse gets OpenAI's 401
`refresh_token_reused`, and is counted). Hypothesis generates the workers (2 to 4), whether each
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

from hermes.model.credentials import AuthStore, GrantRef, GrantState, Post, SignInRequired, grant, refresh

CODEX = GrantRef("openai-codex")


def jwt(exp: float, generation: int = 0) -> str:
    def part(obj: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'exp': int(exp), 'gen': generation})}.sig"


class TokenServer:
    """auth.openai.com's token endpoint, single-use: each refresh token is accepted once."""

    def __init__(self) -> None:
        self.live, self.generation, self.posts = "rt-0", 0, Counter[str]()
        self.faults: list[int] = []
        self.lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                status, reply = server.answer(parse_qs(body).get("refresh_token", [""])[0])
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args: object) -> None:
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
            return 200, {"access_token": jwt(time.time() + 3600, self.generation), "refresh_token": self.live}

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
        outgoing = urllib.request.Request(url, data=request.body, headers=dict(request.headers), method="POST")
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
from hermes.model.credentials import AuthStore, GrantRef, RefreshUnavailable, SignInRequired, refresh
home, url, plan = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
send = http_post(url)
def post(request):
    if plan["die"] == "before_post":
        os.kill(os.getpid(), signal.SIGKILL)
    reply = send(request)
    if plan["die"] == "after_post":
        os.kill(os.getpid(), signal.SIGKILL)
    return reply
try:
    refresh(AuthStore.at(home), GrantRef("openai-codex"), post, force=plan["force"])
    print("ok")
except SignInRequired:
    print("sign_in_again")
except RefreshUnavailable:
    print("unavailable")
"""


def seed_home(home: Path) -> None:
    expired = jwt(time.time() - 60)
    home.mkdir(parents=True)
    (home / "auth.json").write_text(json.dumps({
        "version": 1, "active_provider": "openai-codex",
        "providers": {"openai-codex": {"tokens": {"access_token": expired, "refresh_token": "rt-0"},
                                       "auth_mode": "chatgpt"}},
        "credential_pool": {"openai-codex": [{"id": "dc0001", "label": "me", "auth_type": "oauth", "priority": 0,
                                              "source": "device_code", "access_token": expired,
                                              "refresh_token": "rt-0"}]}}))


def watch(path: Path, stop: threading.Event, seen: list[tuple[int, int]]) -> None:
    """Record (login generation, mirror generation) of every readable state of the file."""
    while not stop.is_set():
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        login = data["providers"]["openai-codex"].get("tokens", {}).get("refresh_token")
        mirror = data["credential_pool"]["openai-codex"][0].get("refresh_token")
        if login and mirror:
            seen.append((int(login[3:]), int(mirror[3:])))
        time.sleep(0.002)


plans = st.lists(st.fixed_dictionaries({"die": st.sampled_from([None, None, "before_post", "after_post"]),
                                        "force": st.booleans()}), min_size=2, max_size=4)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(workers=plans, together=st.booleans(), fault=st.sampled_from([None, None, 429, 500]))
@example(workers=[{"die": "after_post", "force": False}, {"die": None, "force": False}], together=False, fault=None)
def test_refresh_token_is_spent_at_most_once(workers: list[dict[str, object]], together: bool,
                                            fault: int | None) -> None:
    with tempfile.TemporaryDirectory() as scratch, TokenServer().running() as server:
        home = Path(scratch) / "home"
        seed_home(home)
        server.faults = [fault] if fault else []
        stop, seen = threading.Event(), []
        poller = threading.Thread(target=watch, args=(home / "auth.json", stop, seen))
        poller.start()
        argv = [[sys.executable, "-c", WORKER, str(home), server.url, json.dumps(plan)] for plan in workers]
        codes: list[int] = []
        if together:
            running = [subprocess.Popen(a, stdout=subprocess.DEVNULL) for a in argv]
            codes = [p.wait(60) for p in running]
        else:
            codes = [subprocess.run(a, stdout=subprocess.DEVNULL, timeout=60, check=False).returncode for a in argv]
        with suppress(SignInRequired):
            refresh(AuthStore.at(home), CODEX, http_post(server.url))
        stop.set()
        poller.join()
        final = grant(AuthStore.at(home).read(), CODEX)

    assert max(server.posts.values(), default=0) <= 1, f"a refresh token was POSTed twice: {server.posts}"
    assert all(login == mirror for login, mirror in seen), "the device_code mirror diverged from the login"
    assert [g for g, _ in seen] == sorted(g for g, _ in seen), f"an older pair replaced a newer one: {seen}"
    assert final is not None
    if any(code == -9 for code in codes):
        assert final.state(time.time(), 120) is GrantState.SIGN_IN_AGAIN
        assert not final.refresh_token
    else:
        assert final.refresh_token == server.live
        assert final.state(time.time(), 120) is GrantState.LIVE
