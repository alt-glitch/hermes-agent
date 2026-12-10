"""OAUTH-SINGLE-USE-REFRESH: a rotating refresh token is POSTed at most once, across processes.

A local OAuth token server stands in for auth.openai.com: every refresh token it issues works once,
and a second use gets ``invalid_grant`` (the provider then revokes the login). Several real Hermes
processes, each with several threads holding their own pool, find the same expired Codex access token
in one ``auth.json`` and select at the same moment. Exactly one of them may POST; the others must adopt
the pair it saved. Afterwards the stored pair is the one the server still honours. When the login is
also the ``providers.openai-codex`` singleton, half the processes refresh through the chat path's
singleton resolver instead of the pool: one grant, one POST, whichever store a process reads.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

REPO = Path(__file__).resolve().parents[2]
PROCESSES = 4
THREADS = 3

CHILD = r"""
import json, sys, threading, time
from pathlib import Path
from hermes_cli import auth_codex
auth_codex.CODEX_OAUTH_TOKEN_URL = sys.argv[1]  # the fake token server; everything else is the real code
from agent.credential_pool import load_pool

go, threads, mode, out = Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4], []
pools = [load_pool("openai-codex") for _ in range(threads)]
while not go.exists():
    time.sleep(0.005)

def run(pool):
    if mode == "singleton":  # the chat path's own resolver, which refreshes providers.openai-codex
        from hermes_cli.auth import resolve_codex_runtime_credentials
        out.append(resolve_codex_runtime_credentials()["api_key"])
        return
    entry = pool.select()
    out.append(entry.access_token if entry is not None else None)

workers = [threading.Thread(target=run, args=(p,)) for p in pools]
for w in workers:
    w.start()
for w in workers:
    w.join()
print(json.dumps(out))
"""


def _jwt(exp: float, n: int) -> str:
    def b64(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    claims = {"exp": int(exp), "n": n, "https://api.openai.com/auth": {"chatgpt_account_id": "acct-1"}}
    return f"{b64({'alg': 'none'})}.{b64(claims)}.sig"


class TokenServer:
    """Single-use refresh tokens: ``rt-N`` buys ``rt-N+1`` once; every POSTed token is recorded."""

    def __init__(self) -> None:
        self.posted: list[str] = []
        self.live = {"rt-0"}
        self.issued: dict[str, str] = {}  # refresh token -> the access token issued with it
        self.counter = 0
        lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # the test output stays quiet
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                token = (parse_qs(body).get("refresh_token") or [""])[0]
                with lock:
                    server.posted.append(token)
                    valid = token in server.live
                    if valid:
                        server.live.discard(token)
                        server.counter += 1
                        n = server.counter
                        new_rt, new_at = f"rt-{n}", _jwt(time.time() + 3600, n)
                        server.live.add(new_rt)
                        server.issued[new_rt] = new_at
                time.sleep(0.15)  # a slow endpoint widens the race
                if valid:
                    payload, status = {"access_token": new_at, "refresh_token": new_rt, "expires_in": 3600}, 200
                else:
                    payload, status = {"error": "invalid_grant", "error_description": "refresh token already used"}, 400
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/oauth/token"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


@pytest.fixture
def token_server():
    server = TokenServer()
    yield server
    server.httpd.shutdown()


def _seed(home: Path, source: str) -> None:
    expired = _jwt(time.time() - 60, 0)
    row = dict(id="c0", label="work", auth_type="oauth", priority=0, source=source,
               access_token=expired, refresh_token="rt-0")
    store = {"version": 1, "providers": {}, "credential_pool": {"openai-codex": [row]}}
    if source == "device_code":  # what `hermes auth add openai-codex` also writes for old readers
        store["providers"]["openai-codex"] = {"tokens": {"access_token": expired, "refresh_token": "rt-0"},
                                              "auth_mode": "chatgpt"}
        store["active_provider"] = "openai-codex"
    (home / "auth.json").write_text(json.dumps(store))


@pytest.mark.parametrize("source", ["manual:device_code", "device_code"])
def test_concurrent_processes_post_a_rotating_refresh_token_once(tmp_path, token_server, source):
    home = Path(os.environ["HERMES_HOME"])
    _seed(home, source)
    child, go = tmp_path / "child.py", tmp_path / "go"
    child.write_text(CHILD)
    env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(tmp_path), "CODEX_HOME": str(tmp_path / "codex"),
           "PYTHONPATH": str(REPO)}
    modes = ["singleton" if source == "device_code" and n % 2 else "pool" for n in range(PROCESSES)]
    procs = [subprocess.Popen([sys.executable, str(child), token_server.url, str(go), str(THREADS), mode], cwd=REPO,
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for mode in modes]
    time.sleep(1.0)  # let every process import and load its pools before the gun
    go.touch()
    results = [proc.communicate(timeout=120) for proc in procs]
    for proc, (_out, err) in zip(procs, results):
        assert proc.returncode == 0, err[-2000:]

    reused = sorted({t for t in token_server.posted if token_server.posted.count(t) > 1})
    assert not reused, f"refresh tokens POSTed more than once: {reused} (all POSTs: {token_server.posted})"
    assert token_server.posted == ["rt-0"]

    stored = json.loads((home / "auth.json").read_text())
    row = stored["credential_pool"]["openai-codex"][0]
    assert row["refresh_token"] in token_server.live, (row["refresh_token"], token_server.live)
    assert row["access_token"] == token_server.issued[row["refresh_token"]]
    assert row.get("last_status") in (None, "ok")
    served = [token for out, _err in results for token in json.loads(out.strip().splitlines()[-1])]
    assert served == [row["access_token"]] * (PROCESSES * THREADS)
    if source == "device_code":  # the singleton old readers use is written from the pool row
        assert stored["providers"]["openai-codex"]["tokens"]["refresh_token"] == row["refresh_token"]
