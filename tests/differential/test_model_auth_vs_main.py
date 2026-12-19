"""`hermes auth|login|logout` on prepared homes, through `main` and through the rewrite: stdout, stderr,
exit code and the resulting `auth.json` must match.

Each case builds one home twice (`BENCH_HOME` for `main`, `HERMES_HOME` for the rewrite, both fresh
dirs) with the same `auth.json`, `config.yaml`, `.env` and account home (`HOME`, so `~/.claude`,
`~/.qwen` and `~/.codex` are never the real ones), runs the same argv and stdin, and compares.
`auth.json` is compared as data, modulo what is random or a clock reading and justified per key:
row ids a command mints (`<new>`), `updated_at`, `last_status_at`/`status_cleared_at` (wall time of
the run), and keys whose value is null (`main` writes a row's absent status fields as null; both
programs read absent and null alike).

No real provider is ever contacted. `main` hard-codes its OAuth endpoints, so both programs run with
a `sitecustomize.py` shim (written under the test's scratch dir and put first on `PYTHONPATH`; the
checkout is never edited) that sends every request for a host other than this machine to a local
stand-in (`StandIn`), naming the original host in `X-Original-Host`. It replaces only the destination
of the urllib and httpx requests, nothing in either program. A proxy at a dead local port catches any
request the shim would miss. `BROWSER=true` makes "open the browser" a no-op that succeeds.
"""

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

pytestmark = requires_main
NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
FIXED_IDS = {"aaa001", "aaa002", "aaa003", "bbb001", "dc0001", "cc0001"}
CLOCK_KEYS = {"updated_at", "last_status_at", "status_cleared_at"}


SHIM = """
import os
_target = os.environ.get("HERMES_TEST_STANDIN")
if _target:
    from urllib.parse import urlsplit
    import urllib.request as _ur

    def _move(url):
        parts = urlsplit(url)
        if parts.hostname in ("127.0.0.1", "localhost", "::1"):
            return url, None
        return _target + parts.path + ("?" + parts.query if parts.query else ""), parts.netloc

    import http.client as _hc

    # urllib: each hop keeps its URL (so a client's same-origin check, which drops credentials on a redirect to
    # another host, sees the host it asked for) and is connected to the stand-in underneath, plain HTTP, its
    # host named in X-Original-Host. Every such hop ends at the stand-in, so no proxy is consulted.
    _ur.getproxies = lambda: {}
    _do_open = _ur.AbstractHTTPHandler.do_open
    _stand_in = urlsplit(_target)

    def do_open(self, http_class, req, **kwargs):
        moved, host = _move(req.full_url)
        if not host:
            return _do_open(self, http_class, req, **kwargs)
        req.add_unredirected_header("X-original-host", host)

        def connect(_host, timeout=None, **_ignored):
            return _hc.HTTPConnection(_stand_in.hostname, _stand_in.port, timeout=timeout)

        return _do_open(self, connect, req)

    _ur.AbstractHTTPHandler.do_open = do_open
    try:
        import httpx as _hx
    except ImportError:
        _hx = None
    if _hx is not None:
        _send = _hx.Client.send

        def send(self, request, *args, **kwargs):
            moved, host = _move(str(request.url))
            if host:
                request.url = _hx.URL(moved)
                request.headers["Host"] = request.url.netloc.decode()
                request.headers["X-Original-Host"] = host
            return _send(self, request, *args, **kwargs)

        _hx.Client.send = send
"""
Reply = tuple[int, dict[str, str], bytes]


class StandIn:
    """Every provider endpoint the programs call, as one local server: `routes[(host, path)]` answers
    a request (method, headers, body); anything unrouted gets a 503. Every request is recorded."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Callable[[str, dict[str, str], bytes], Reply]] = {}
        self.seen: list[tuple[str, str, str, dict[str, str], bytes]] = []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                host = self.headers.get("X-Original-Host") or self.headers.get("Host") or ""
                path = self.path.split("?", 1)[0]
                headers = {k.lower(): v for k, v in self.headers.items()}
                stand_in.seen.append((self.command, host, path, headers, body))
                route = stand_in.routes.get((host, path))
                status, sent, data = route(self.command, headers, body) if route else (503, {}, b"{}")
                self.send_response(status)
                for key, value in {"Content-Type": "application/json", **sent}.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    @contextmanager
    def running(self) -> Generator[StandIn]:
        thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.http.shutdown()
            self.http.server_close()


def network(case: Path, stand_in: StandIn) -> dict[str, str]:
    """The environment that routes both programs' requests to *stand_in*."""
    shim = case / "shim"
    shim.mkdir(exist_ok=True)
    (shim / "sitecustomize.py").write_text(SHIM)
    return {
        "HERMES_TEST_STANDIN": stand_in.url,
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "HTTP_PROXY": "http://127.0.0.1:9",
        "NO_PROXY": "127.0.0.1,localhost",
        "BROWSER": "true",
        "_SHIM": str(shim),
    }


def jwt(claims: dict[str, Any]) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, indent=2))


def launch(side: str, case: Path, argv: list[str], env: dict[str, str]) -> tuple[list[str], dict[str, str], Path]:
    """The command, environment and working directory one side runs *argv* with."""
    home, user = case / side / "home", case / side / "user"
    base = dict(CAPTURE, HOME=str(user), **env)
    shim = base.pop("_SHIM", "")
    base["HERMES_HOME"] = str(home)
    base["HERMES_SHARED_AUTH_DIR"] = str(case / side / "shared")
    if side == "new":
        base["PYTHONPATH"] = shim
        return [str(NEW), *argv], base, case / side
    found = environment()
    base.update({k: found[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    base["PYTHONPATH"] = ":".join(p for p in (shim, base["PYTHONPATH"]) if p)
    assert CHECKOUT is not None
    return [str(hermes()), *argv], base, CHECKOUT


def run(side: str, case: Path, argv: list[str], env: dict[str, str], stdin: str) -> tuple[str, str, int]:
    command, environ, cwd = launch(side, case, argv, env)
    done = subprocess.run(command, env=environ, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=180,
                          check=False)
    return done.stdout, done.stderr, done.returncode


def prepare(case: Path, files: dict[str, Any]) -> None:
    """The same home and account home on both sides: `home/<rel>` and `user/<rel>` keys."""
    for side in ("main", "new"):
        (case / side / "home").mkdir(parents=True, exist_ok=True)
        (case / side / "user").mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            write(case / side / rel, data)


def scrub(text: str, case: Path, side: str) -> str:
    text = text.replace(str(case / side), "<case>")
    return re.sub(r"\b(?!(?:" + "|".join(FIXED_IDS) + r")\b)[0-9a-f]{6}\b", "<new>", text)


CLOCK_TEXT = re.compile(r"\b(\d{1,2}):(\d{2})\b|\b(\d+)h (\d{1,2})m\b")


def same_but_clock(ours: str, main: str, slack: int = 1) -> bool:
    """Equal text, except that a time of day (`21:57`) or a time left (`2h 44m`) may differ by *slack*
    minutes: each side computes it from its own clock, and the two runs are seconds apart."""
    def minutes(match: re.Match[str]) -> int:
        hours, mins = (match[1], match[2]) if match[1] is not None else (match[3], match[4])
        return int(hours) * 60 + int(mins)

    a, b = list(CLOCK_TEXT.finditer(ours)), list(CLOCK_TEXT.finditer(main))
    if CLOCK_TEXT.sub("<t>", ours) != CLOCK_TEXT.sub("<t>", main) or len(a) != len(b):
        return False
    gaps = (abs(minutes(x) - minutes(y)) for x, y in zip(a, b, strict=True))
    return all(min(gap, 1440 - gap) <= slack for gap in gaps)


def stored(case: Path, side: str) -> Any:
    path = case / side / "home" / "auth.json"
    if not path.exists():
        return None
    return clean(json.loads(path.read_text().replace(str(case / side), "<case>")))


def clean(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in CLOCK_KEYS or item is None:
                continue
            if key == "id" and item not in FIXED_IDS:
                item = "<new>"
            out[key] = clean(item)
        return out
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def compare(
    case: Path,
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    stdin: str = "",
    stand_in: StandIn | None = None,
    store: bool = True,
) -> list[tuple[str, str, str, dict[str, str], bytes]]:
    """Run *argv* through both; returns what each side sent to the stand-in (main's, then the rewrite's)."""
    env = env or {}
    with (stand_in or StandIn()).running() as server:
        env = {**network(case, server), **env}
        got, sent = {}, []
        for side in ("main", "new"):
            server.seen.clear()
            got[side] = run(side, case, argv, env, stdin)
            sent.append(list(server.seen))
    for index, name in enumerate(("stdout", "stderr")):
        assert scrub(got["new"][index], case, "new") == scrub(got["main"][index], case, "main"), f"{argv} {name}"
    assert got["new"][2] == got["main"][2], f"{argv} exit code"
    if store:
        assert stored(case, "new") == stored(case, "main"), f"{argv} auth.json"
    elif (case / "main" / "home" / "auth.json").exists():  # the next command starts from the same file
        (case / "new" / "home" / "auth.json").write_text((case / "main" / "home" / "auth.json").read_text())
    return sent


NOW = time.time()
CODEX_ACCESS = jwt(
    {
        "exp": int(NOW + 86400),
        "email": "me@example.com",
        "https://api.openai.com/auth": {"chatgpt_account_id": "acct", "chatgpt_user_id": "u1"},
    }
)
NOUS_ACCESS = jwt({"exp": int(NOW + 3600), "iat": int(NOW - 60), "scope": "inference:invoke", "email": "n@example.com"})


def row(row_id: str, label: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": row_id,
        "label": label,
        "auth_type": "api_key",
        "priority": 0,
        "source": "manual",
        "access_token": f"sk-or-{label}-key-0001",
        "base_url": "https://openrouter.ai/api/v1",
        "request_count": 0,
        **fields,
    }


def statuses() -> dict[str, Any]:
    return {
        "version": 1,
        "credential_pool": {
            "openrouter": [
                row("aaa001", "first"),
                row(
                    "aaa002",
                    "limited",
                    priority=1,
                    last_status="exhausted",
                    last_status_at=NOW,
                    last_error_code=429,
                    last_error_reason="rate_limit",
                    last_error_reset_at=NOW + 3 * 3600 + 30,
                ),
                row(
                    "aaa003",
                    "gone",
                    priority=2,
                    last_status="dead",
                    last_status_at=NOW,
                    last_error_code=401,
                    last_error_reason="invalid_token",
                ),
            ]
        },
    }


SCENARIOS: dict[str, tuple[dict[str, Any], dict[str, str]]] = {
    "empty": ({}, {}),
    "env-keys": (
        {"home/.env": "DEEPSEEK_API_KEY=sk-deepseek-from-dotenv\n"},
        {"OPENROUTER_API_KEY": "sk-or-env-key-0001", "OPENROUTER_API_KEY_2": "sk-or-env-key-0002"},
    ),
    "statuses": ({"home/auth.json": statuses()}, {}),
    "codex": (
        {
            "home/auth.json": {
                "version": 1,
                "active_provider": "openai-codex",
                "providers": {
                    "openai-codex": {
                        "tokens": {"access_token": CODEX_ACCESS, "refresh_token": "rt-codex-1"},
                        "auth_mode": "chatgpt",
                        "last_refresh": "2026-12-01T00:00:00Z",
                    }
                },
            },
            "home/config.yaml": "model:\n  provider: openai-codex\n  default: gpt-5\n",
        },
        {},
    ),
    "nous": (
        {
            "home/auth.json": {
                "version": 1,
                "active_provider": "nous",
                "providers": {
                    "nous": {
                        "access_token": NOUS_ACCESS,
                        "refresh_token": "rt-nous-1",
                        "client_id": "hermes-cli",
                        "portal_base_url": "https://portal.nousresearch.com",
                        "scope": "inference:invoke",
                        "inference_base_url": "https://inference-api.nousresearch.com/v1",
                        "token_type": "Bearer",
                        "obtained_at": datetime.fromtimestamp(NOW - 60, UTC).isoformat(),
                        "expires_at": "2099-01-01T00:00:00+00:00",
                        "agent_key": NOUS_ACCESS,
                    }
                },
            }
        },
        {},
    ),
    "claude": (
        {
            "home/config.yaml": "model:\n  provider: anthropic\n",
            "user/.claude/.credentials.json": {
                "claudeAiOauth": {
                    "accessToken": "sk-ant-oat01-claude-code",
                    "refreshToken": "sk-ant-ort01-claude",
                    "expiresAt": int(NOW * 1000) + 3600_000,
                    "scopes": ["user:inference"],
                }
            },
        },
        {},
    ),
    "qwen": (
        {
            "user/.qwen/oauth_creds.json": {
                "access_token": "qwen-access-1",
                "refresh_token": "qwen-rt-1",
                "token_type": "Bearer",
                "resource_url": "portal.qwen.ai",
                "expiry_date": int(NOW * 1000) + 3600_000,
            }
        },
        {},
    ),
    "minimax": (
        {
            "home/auth.json": {
                "version": 1,
                "providers": {
                    "minimax-oauth": {
                        "provider": "minimax-oauth",
                        "region": "global",
                        "portal_base_url": "https://api.minimax.io",
                        "inference_base_url": "https://api.minimax.io/anthropic",
                        "client_id": "c",
                        "access_token": "mm-access-1",
                        "refresh_token": "mm-rt-1",
                        "expires_at": "2099-01-01T00:00:00+00:00",
                        "expires_in": 3600,
                    }
                },
            }
        },
        {},
    ),
    "no-adopt": ({"home/config.yaml": "auth:\n  adopt_external_logins: false\n"}, {}),
}

COMMANDS: dict[str, list[list[str]]] = {
    "empty": [
        ["login"],
        ["login", "--provider", "anthropic"],
        ["logout"],
        ["auth", "list"],
        ["auth", "status", "nous"],
        ["auth", "status", "openai-codex"],
        ["auth", "status", "anthropic"],
        ["auth", "status", "foo"],
        ["auth", "remove", "openrouter", "1"],
        ["auth", "reset", "openrouter"],
        ["auth", "refresh", "openrouter"],
        ["auth", "logout", "nous"],
        ["auth", "disconnect", "nous"],
        ["auth", "add", "foo"],
        ["auth", "add", "gemini"],
        ["auth", "add", "google"],
        ["auth", "add", "google-ai-ultra"],
        ["auth", "add", "solstice"],
        ["auth", "add", "copilot"],
        ["auth", "status", "spotify"],
        ["auth", "logout", "nous", "--sub", "x"],
        ["logout", "--provider", "xai-oauth"],
        ["auth", "status", "xai-oauth"],
        ["auth", "status", "qwen-oauth"],
        ["auth", "status", "minimax-oauth"],
    ],
    "env-keys": [
        ["auth", "list"],
        ["auth", "status", "openrouter"],
        ["auth", "status", "deepseek"],
        ["auth", "list", "openrouter"],
        ["auth", "remove", "deepseek", "1"],
        ["auth", "list"],
    ],
    "statuses": [
        ["auth", "list"],
        ["auth", "list", "OpenRouter"],
        ["auth", "reset", "openrouter", "limited"],
        ["auth", "list"],
        ["auth", "priority", "openrouter", "gone", "0"],
        ["auth", "list"],
        ["auth", "priority", "openrouter", "1", "9"],
        ["auth", "remove", "openrouter", "aaa002"],
        ["auth", "remove", "openrouter", "nope"],
        ["auth", "reset", "openrouter"],
        ["auth", "list"],
        ["auth", "refresh", "openrouter", "1"],
        ["auth", "refresh", "openrouter"],
        ["auth", "add", "openrouter", "--api-key", "sk-or-added-key-0009", "--label", "added"],
        ["auth", "add", "openrouter", "--api-key", "sk-or-added-key-0010", "--priority", "0"],
        ["auth", "list"],
    ],
    "codex": [
        ["auth", "list"],
        ["auth", "status", "openai-codex"],
        ["auth", "list", "openai-codex"],
        ["auth", "remove", "openai-codex", "1"],
        ["auth", "list"],
        ["logout", "--provider", "openai-codex"],
    ],
    "nous": [["auth", "list"], ["auth", "status", "nous"], ["logout"], ["auth", "status", "nous"]],
}
# `main`'s `auth status nous` rewrites the login (derived expiry and key fields, TLS block) while it
# reports; the rewrite's status only reads (READ-SURFACE-DIVERGENCE, notes/bugclasses/config-auth-providers.md).
READ_ONLY_IN_REWRITE = {("auth", "status", "nous")}
_MORE: dict[str, list[list[str]]] = {
    "claude": [
        ["auth", "list"],
        ["auth", "status", "anthropic"],
        ["auth", "remove", "anthropic", "1"],
        ["auth", "list"],
    ],
    "qwen": [["auth", "list"], ["auth", "list", "qwen-oauth"], ["auth", "remove", "qwen-oauth", "1"]],
    "minimax": [["auth", "list"], ["auth", "status", "minimax-oauth"], ["auth", "logout", "minimax-oauth"]],
    "no-adopt": [["auth", "list"], ["auth", "list", "anthropic"], ["auth", "status", "openai-codex"]],
}
COMMANDS.update(_MORE)


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_pool_commands_match_main(scenario: str, tmp_path: Path) -> None:
    files, env = SCENARIOS[scenario]
    prepare(tmp_path, files)
    for argv in COMMANDS[scenario]:
        compare(tmp_path, argv, env=env, store=tuple(argv) not in READ_ONLY_IN_REWRITE)


def test_api_key_prompt_matches_main(tmp_path: Path) -> None:
    """The key pasted on stdin (no terminal: the prompt reads stdin as `getpass` does)."""
    prepare(tmp_path, {})
    compare(tmp_path, ["auth", "add", "deepseek"], stdin="sk-deepseek-pasted-0001\n")
    compare(tmp_path, ["auth", "add", "deepseek", "--type", "api-key"], stdin="")
    compare(tmp_path, ["auth", "list"])


def test_menu_matches_main(tmp_path: Path) -> None:
    prepare(tmp_path, {"home/auth.json": statuses()})
    compare(tmp_path, ["auth"], stdin="5\n")
    compare(tmp_path, ["auth"], stdin="3\nopenrouter\n")
    compare(tmp_path, ["auth"], stdin="4\nopenrouter\n2\n")
    compare(tmp_path, ["auth"], stdin="2\nopenrouter\nfirst\n")
    compare(tmp_path, ["auth"], stdin="1\ndeepseek\nmine\n", env={})


def test_files_main_wrote_load_in_the_rewrite_and_back(tmp_path: Path) -> None:
    """`main` adds and benches; the rewrite lists what `main` wrote, and `main` lists what the rewrite wrote."""
    prepare(tmp_path, {"home/auth.json": statuses()})
    for argv in (["auth", "add", "openrouter", "--api-key", "sk-or-from-main-0001"], ["auth", "reset", "openrouter"]):
        run("main", tmp_path, argv, {}, "")
    (tmp_path / "new" / "home" / "auth.json").write_text((tmp_path / "main" / "home" / "auth.json").read_text())
    compare(tmp_path, ["auth", "list"])
    run("new", tmp_path, ["auth", "add", "openrouter", "--api-key", "sk-or-from-new-0002", "--label", "n"], {}, "")
    (tmp_path / "main" / "home" / "auth.json").write_text((tmp_path / "new" / "home" / "auth.json").read_text())
    compare(tmp_path, ["auth", "list"])


if os.environ.get("HERMES_AUTH_DIFF_DEBUG"):  # print both sides of one command while developing

    def test_debug(tmp_path: Path) -> None:
        name, argv = os.environ["HERMES_AUTH_DIFF_DEBUG"].split(":", 1)
        prepare(tmp_path, SCENARIOS[name][0])
        for side in ("main", "new"):
            print(side, run(side, tmp_path, argv.split(), SCENARIOS[name][1], ""))
        print(json.dumps({s: stored(tmp_path, s) for s in ("main", "new")}, indent=1))


def test_standin_routes_both_urllib_clients_and_preserves_redirect_authority(tmp_path: Path) -> None:
    script = """
import urllib.request as http
with http.urlopen("https://first.invalid/start", timeout=3) as response:
    assert response.read() == b"arrived"
with http.build_opener().open(fullurl="https://third.invalid/exchange", data=b"synthetic", timeout=3) as response:
    assert response.read() == b"accepted"
"""
    with StandIn().running() as server:
        env = network(tmp_path, server)
        env["PYTHONPATH"] = env.pop("_SHIM")
        env["HOME"] = str(tmp_path)
        server.routes["first.invalid", "/start"] = lambda *_: (302, {"Location": "https://second.invalid/end"}, b"")
        server.routes["second.invalid", "/end"] = lambda *_: (200, {}, b"arrived")
        server.routes["third.invalid", "/exchange"] = lambda *_: (200, {}, b"accepted")
        subprocess.run([sys.executable, "-c", script], env=env, check=True, timeout=15)
    assert [(verb, host, path, body) for verb, host, path, _, body in server.seen] == [
        ("GET", "first.invalid", "/start", b""),
        ("GET", "second.invalid", "/end", b""),
        ("POST", "third.invalid", "/exchange", b"synthetic"),
    ]
