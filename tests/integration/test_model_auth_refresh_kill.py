"""Refresh across real processes killed at random moments: a refresh token reaches the token endpoint at
most once, and the store ends refreshed or "sign in again" (OAUTH-SINGLE-USE-REFRESH, formal/oauth_refresh).

Three grant shapes, each against a local stand-in token endpoint that rotates the refresh token on
every accepted request and refuses a reused one:

- Codex: the login's pair under `providers.openai-codex.tokens`, mirrored by a `device_code` row,
  refresh token in the form body.
- Nous: the login's pair flat on `providers.nous`, refresh token in the `x-nous-refresh-token` header,
  a scope-widening request first (the stand-in grants it).
- Claude Code: the pair in `~/.claude/.credentials.json`, a pool row standing for it, the file written
  under its own lock.

Each round starts 2 to 5 worker processes that refresh at once (some forced), SIGKILLs some at random
times from outside, and makes others kill themselves right after the endpoint answered and before the
commit. Then one more refresh runs in this process.
"""

from __future__ import annotations

import base64
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from hermes.model.credentials import (
    AuthStore,
    GrantRef,
    GrantState,
    Places,
    RefreshUnavailable,
    SignInRequired,
    grant,
    refresh,
)


def jwt(claims: dict[str, Any]) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def access(generation: int) -> str:
    now = int(time.time())
    return jwt({"exp": now + 3600, "iat": now, "gen": generation, "scope": "inference:invoke cloud_agents:manage"})


class Endpoint:
    """A single-use token endpoint: each refresh token is accepted once and replaced."""

    def __init__(self, token_of: Callable[[dict[str, str], dict[str, str]], str]) -> None:
        self.live, self.generation, self.posts = "rt-0", 0, Counter[str]()
        self.lock = threading.Lock()
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {k: v[0] for k, v in parse_qs(raw).items()}
                status, reply = endpoint.answer(token_of({k.lower(): v for k, v in self.headers.items()}, body))
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    def answer(self, token: str) -> tuple[int, dict[str, Any]]:
        with self.lock:
            self.posts[token] += 1
            if token != self.live:
                return 401, {"error": "invalid_grant", "error_description": "refresh token reused"}
            self.generation += 1
            self.live = f"rt-{self.generation}"
            return 200, {
                "access_token": access(self.generation),
                "refresh_token": self.live,
                "expires_in": 3600,
                "scope": "inference:invoke cloud_agents:manage",
            }


def form_token(headers: dict[str, str], body: dict[str, str]) -> str:
    return body.get("refresh_token", "")


def header_token(headers: dict[str, str], body: dict[str, str]) -> str:
    return headers.get("x-nous-refresh-token", "")


def seed_codex(home: Path, user: Path) -> GrantRef:
    stale = jwt({"exp": int(time.time()) - 60})
    write(
        home / "auth.json",
        {
            "version": 1,
            "providers": {
                "openai-codex": {"tokens": {"access_token": stale, "refresh_token": "rt-0"}, "auth_mode": "chatgpt"}
            },
            "credential_pool": {
                "openai-codex": [
                    {
                        "id": "dc0001",
                        "label": "me",
                        "auth_type": "oauth",
                        "priority": 0,
                        "source": "device_code",
                        "access_token": stale,
                        "refresh_token": "rt-0",
                    }
                ]
            },
        },
    )
    return GrantRef("openai-codex")


def seed_nous(home: Path, user: Path) -> GrantRef:
    stale = jwt({"exp": int(time.time()) - 60, "scope": "inference:invoke"})
    write(
        home / "auth.json",
        {
            "version": 1,
            "providers": {
                "nous": {
                    "access_token": stale,
                    "refresh_token": "rt-0",
                    "client_id": "hermes-cli",
                    "scope": "inference:invoke",
                    "portal_base_url": "https://portal.nousresearch.com",
                }
            },
        },
    )
    return GrantRef("nous")


def seed_claude(home: Path, user: Path) -> GrantRef:
    write(
        user / ".claude" / ".credentials.json",
        {
            "claudeAiOauth": {
                "accessToken": "sk-ant-oat01-stale",
                "refreshToken": "rt-0",
                "expiresAt": 1000,
                "subscriptionType": "max",
            }
        },
    )
    write(
        home / "auth.json",
        {
            "version": 1,
            "credential_pool": {
                "anthropic": [
                    {
                        "id": "cc0001",
                        "label": "claude_code",
                        "auth_type": "oauth",
                        "priority": 0,
                        "source": "claude_code",
                        "secret_fingerprint": "sha256:0000000000000000",
                    }
                ]
            },
        },
    )
    return GrantRef("anthropic", "cc0001")


SHAPES = {"codex": (seed_codex, form_token), "nous": (seed_nous, header_token), "claude": (seed_claude, form_token)}


def write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


WORKER = """
import json, os, signal, sys, urllib.error, urllib.request
from pathlib import Path
from hermes.model.credentials import (AuthStore, GrantRef, Places, RefreshUnavailable, SignInRequired, TokenReply,
                                      refresh)
home, user, url, ref, plan = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4]), json.loads(sys.argv[5])
def post(request):
    outgoing = urllib.request.Request(url, data=request.body, headers=dict(request.headers), method="POST")
    try:
        with urllib.request.urlopen(outgoing, timeout=10) as reply:
            answer = TokenReply(reply.status, reply.read())
    except urllib.error.HTTPError as error:
        answer = TokenReply(error.code, error.read())
    if plan["die_after_post"]:
        os.kill(os.getpid(), signal.SIGKILL)
    return answer
try:
    refresh(AuthStore.at(home), GrantRef(*ref), post, force=plan["force"], places=Places(Path(home), Path(user), {}))
    print("ok")
except (SignInRequired, RefreshUnavailable) as error:
    print(type(error).__name__)
"""


def poster(url: str) -> Callable:
    """The workers' transport, in this process: every request goes to the stand-in."""
    import urllib.error
    import urllib.request

    from hermes.model.credentials import TokenReply

    def post(request: Any) -> TokenReply:
        outgoing = urllib.request.Request(url, data=request.body, headers=dict(request.headers), method="POST")
        try:
            with urllib.request.urlopen(outgoing, timeout=10) as reply:
                return TokenReply(reply.status, reply.read())
        except urllib.error.HTTPError as error:
            return TokenReply(error.code, error.read())

    return post


def round_of(shape: str, seed: int) -> None:
    rng = random.Random(seed)
    seed_home, token_of = SHAPES[shape]
    endpoint = Endpoint(token_of)
    thread = threading.Thread(target=endpoint.http.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory() as scratch:
            home, user = Path(scratch) / "home", Path(scratch) / "user"
            ref = seed_home(home, user)
            plans = [
                {"force": rng.random() < 0.3, "die_after_post": rng.random() < 0.25} for _ in range(rng.randint(2, 5))
            ]
            env = {**os.environ, "HOME": str(user)}
            procs = [
                subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        WORKER,
                        str(home),
                        str(user),
                        endpoint.url,
                        json.dumps([ref.provider, ref.row_id]),
                        json.dumps(plan),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                )
                for plan in plans
            ]
            for proc in procs:  # kills from outside, at any moment
                if rng.random() < 0.3:
                    time.sleep(rng.uniform(0, 0.4))
                    with suppress(ProcessLookupError):
                        os.kill(proc.pid, signal.SIGKILL)
            codes = [proc.wait(60) for proc in procs]
            places = Places(home, user, {})
            with suppress(SignInRequired, RefreshUnavailable):
                refresh(AuthStore.at(home), ref, poster(endpoint.url), places=places)
            final = grant(AuthStore.at(home).read(), ref, places)
            assert max(endpoint.posts.values(), default=0) <= 1, f"a refresh token was POSTed twice: {endpoint.posts}"
            assert final is not None
            state = final.state(time.time(), 120)
            assert state in (GrantState.LIVE, GrantState.SIGN_IN_AGAIN), (state, codes, endpoint.posts)
            if state is GrantState.LIVE:
                assert final.refresh_token == endpoint.live, (final.refresh_token, endpoint.live)
            if ref.row_id is None:
                data = json.loads((home / "auth.json").read_text())
                for row in data.get("credential_pool", {}).get(ref.provider, []):
                    if row.get("source") == "device_code" and row.get("last_status") != "dead":
                        assert row.get("refresh_token") == final.refresh_token
    finally:
        endpoint.http.shutdown()
        endpoint.http.server_close()


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("seed", range(int(os.environ.get("AUTH_KILL_ROUNDS", "8"))))
def test_refresh_survives_kills(shape: str, seed: int) -> None:
    round_of(shape, seed)
