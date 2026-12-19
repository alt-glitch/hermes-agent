"""Sign-in and refresh flows, through `main` and through the rewrite, against local stand-ins for every
provider endpoint (`test_model_auth_vs_main.StandIn`, reached through the same `sitecustomize.py` shim
that module documents: `main` hard-codes its OAuth hosts, so only the destination of each request is
moved, never an endpoint constant in either program).

Compared: stdout, stderr and exit code (PKCE values, `state` and the stand-in's port are random and
scrubbed), the resulting `auth.json` modulo row ids and clock readings (the keys in `CLOCK`, each a
wall-time stamp or a lifetime counted from one), and what the stand-in received: method, host, path
and every body field except the per-run random ones (`code_challenge`, `code_verifier`, `state`).
"""

import json
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
import test_model_auth_vs_main as base
from main_tree import requires_main
from test_model_auth_vs_main import StandIn, jwt, prepare

pytestmark = requires_main
NOW = time.time()
CLOCK = {
    "obtained_at",
    "expires_at",
    "expires_in",
    "grant_obtained_at",
    "agent_key_obtained_at",
    "agent_key_expires_at",
    "agent_key_expires_in",
    "last_refresh",
    "expires_at_ms",
    "refresh_expires_at",
    "updated_at",
    "last_status_at",
    "status_cleared_at",
}
RANDOM_FIELDS = {"code_challenge", "code_verifier", "state", "x-request-id"}


def ok(payload: Any, status: int = 200, headers: dict[str, str] | None = None):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return lambda method, sent, body: (status, headers or {}, data)


class sequence:  # lower case: used like the reply factories beside it
    """Answers in turn, the last one repeated; `reset` before each side's run."""

    def __init__(self, *replies: Any) -> None:
        self.replies, self.n = replies, 0

    def reset(self) -> None:
        self.n = 0

    def __call__(self, method: str, sent: dict[str, str], body: bytes):
        reply = self.replies[min(self.n, len(self.replies) - 1)]
        self.n += 1
        return reply(method, sent, body)


def fields(body: bytes) -> dict[str, Any]:
    try:
        found = json.loads(body)
    except ValueError:
        found = {k: v[0] for k, v in parse_qs(body.decode()).items()}
    return {k: v for k, v in found.items() if k not in RANDOM_FIELDS} if isinstance(found, dict) else {}


def requests_of(seen: list) -> list[tuple[str, str, str, dict[str, Any]]]:
    return [(method, host, path, fields(body)) for method, host, path, _headers, body in seen]


def clean(value: Any, ignored: frozenset[str] = frozenset()) -> Any:
    """*ignored*: keys a caller's scenario does not judge, beyond the clock readings."""
    if isinstance(value, dict):
        return {
            k: ("<new>" if k == "id" and v not in base.FIXED_IDS else clean(v, ignored))
            for k, v in value.items()
            if k not in CLOCK and k not in ignored and v is not None
        }
    if isinstance(value, list):
        return [clean(v, ignored) for v in value]
    return value


def scrub(text: str, case: Path, side: str, port: str) -> str:
    # `main`'s HTTP client names the URL it was sent to, which the shim moved to the stand-in.
    text = text.replace(f"http://127.0.0.1:{port}/api/oauth/", "https://portal.nousresearch.com/api/oauth/")
    text = base.scrub(text, case, side).replace(port, "<port>")
    text = re.sub(r"(code_challenge|state|callback_url)=[^&\s]+", r"\1=<random>", text)
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.[0-9a-z<>]+)?\+00:00", "<time>", text)  # login time
    return re.sub(r"/callback/[A-Za-z0-9_-]+", "/callback/<nonce>", text)


def both(
    case: Path, argv: list[str], stand_in: StandIn, *, env: dict[str, str] | None = None, stdin: str = "", live=None,
    ignored: frozenset[str] = frozenset(),
) -> list[list[tuple[str, str, str, dict[str, Any]]]]:
    """Run through both programs; compare output and store; return what each sent."""
    results, sent = {}, []
    with stand_in.running() as server:
        environ = {**base.network(case, server), **(env or {})}
        for side in ("main", "new"):
            server.seen.clear()
            for route in server.routes.values():
                getattr(route, "reset", lambda: None)()
            results[side] = (live or run_plain)(side, case, argv, environ, stdin)
            sent.append(requests_of(server.seen))
    port = stand_in.url.rsplit(":", 1)[1]
    for index, name in enumerate(("stdout", "stderr")):
        new, old = (scrub(results[s][index], case, s, port) for s in ("new", "main"))
        assert new == old, f"{argv} {name}"
    assert results["new"][2] == results["main"][2], f"{argv} exit code"
    stores = [
        clean(json.loads(p.read_text().replace(str(case / s), "<case>")), ignored) if p.exists() else None
        for s in ("main", "new")
        for p in [case / s / "home" / "auth.json"]
    ]
    assert stores[1] == stores[0], f"{argv} auth.json\n" + "\n".join(differences(stores[0], stores[1]))
    assert sent[1] == sent[0], f"{argv} requests"
    return sent


def differences(main: Any, new: Any, at: str = "") -> list[str]:
    if isinstance(main, dict) and isinstance(new, dict):
        return [
            line
            for key in sorted(set(main) | set(new))
            for line in differences(main.get(key), new.get(key), f"{at}/{key}")
        ]
    if isinstance(main, list) and isinstance(new, list) and len(main) == len(new):
        return [
            line for i, (a, b) in enumerate(zip(main, new, strict=True)) for line in differences(a, b, f"{at}[{i}]")
        ]
    return [] if main == new else [f"{at}: main={main!r} new={new!r}"]


def run_plain(side: str, case: Path, argv: list[str], env: dict[str, str], stdin: str) -> tuple[str, str, int]:
    return base.run(side, case, argv, env, stdin)


# Nous -----------------------------------------------------------------------------------------

NOUS_TOKEN = jwt(
    {
        "exp": int(NOW + 7200),
        "iat": int(NOW),
        "scope": "inference:invoke cloud_agents:manage",
        "email": "nous-user@example.com",
    }
)
DEVICE = {
    "device_code": "dev-1",
    "user_code": "ABCD-EFGH",
    "verification_uri": "https://portal.nousresearch.com/device",
    "verification_uri_complete": "https://portal.nousresearch.com/device?code=ABCD-EFGH",
    "expires_in": 30,
    "interval": 1,
}


def nous_stand_in(token_replies: list) -> StandIn:
    stand_in = StandIn()
    host = "portal.nousresearch.com"
    stand_in.routes[(host, "/api/oauth/device/code")] = ok(DEVICE)
    stand_in.routes[(host, "/api/oauth/token")] = sequence(*token_replies)
    return stand_in


GRANTED = ok(
    {
        "access_token": NOUS_TOKEN,
        "refresh_token": "nous-rt-1",
        "expires_in": 7200,
        "token_type": "Bearer",
        "scope": "inference:invoke cloud_agents:manage",
    }
)


@pytest.mark.parametrize(
    "case_name, replies",
    [
        ("approved", [ok({"error": "authorization_pending"}, 400), GRANTED]),
        ("denied", [ok({"error": "access_denied", "error_description": "User declined"}, 400)]),
        ("expired", [ok({"error": "expired_token", "error_description": "Code expired"}, 400)]),
        ("other", [ok({"error": "server_said_no"}, 400)]),
    ],
)
def test_nous_device_login(case_name: str, replies: list, tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "nous", "--no-browser"], nous_stand_in(replies))
    if case_name == "approved":
        both(tmp_path, ["auth", "list"], StandIn())
        both(tmp_path, ["auth", "status", "nous"], StandIn())


def test_nous_portal_down(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "nous", "--no-browser", "--label", "work"], StandIn())


def test_nous_refresh(tmp_path: Path) -> None:
    """A login whose token is due: `auth refresh` spends the refresh token in the header, once."""
    stale = jwt({"exp": int(NOW - 10), "iat": int(NOW - 3600), "scope": "inference:invoke cloud_agents:manage"})
    login = {
        "access_token": stale,
        "refresh_token": "nous-rt-0",
        "client_id": "hermes-cli",
        "portal_base_url": "https://portal.nousresearch.com",
        "scope": "inference:invoke cloud_agents:manage",
        "inference_base_url": "https://inference-api.nousresearch.com/v1",
        "token_type": "Bearer",
        "obtained_at": "2026-12-10T00:00:00+00:00",
        "expires_at": "2026-12-10T01:00:00+00:00",
    }
    prepare(tmp_path, {"home/auth.json": {"version": 1, "active_provider": "nous", "providers": {"nous": login}}})
    both(tmp_path, ["auth", "list"], StandIn())
    stand_in = nous_stand_in([GRANTED])
    sent = both(tmp_path, ["auth", "refresh", "nous"], stand_in)
    assert [r[2] for r in sent[1]] == ["/api/oauth/token"]


@pytest.mark.parametrize("active", ["nous", "openrouter", None])
def test_nous_refresh_refused(tmp_path: Path, active: str | None) -> None:
    """The Portal refuses the refresh token: `auth refresh` says the sign-in cannot be renewed, and the store
    records the refusal as the pool's own path does (`credential_pool_refresh_failure`), the login made the
    active provider as `main`'s pool writes it."""
    stale = jwt({"exp": int(NOW - 10), "iat": int(NOW - 3600), "scope": "inference:invoke"})
    login = {
        "access_token": stale,
        "refresh_token": "nous-rt-0",
        "client_id": "hermes-cli",
        "portal_base_url": "https://portal.nousresearch.com",
        "scope": "inference:invoke",
        "inference_base_url": "https://inference-api.nousresearch.com/v1",
        "token_type": "Bearer",
        "obtained_at": "2026-12-10T00:00:00+00:00",
        "expires_at": "2026-12-10T01:00:00+00:00",
    }
    prepare(tmp_path, {"home/auth.json": {"version": 1, "active_provider": active, "providers": {"nous": login}}})
    refused = ok({"error": "invalid_grant", "error_description": "Refresh token has been revoked"}, 400)
    # `at` is the refusal's wall-clock stamp.
    both(tmp_path, ["auth", "refresh", "nous"], nous_stand_in([refused]), ignored=frozenset({"at"}))


# Codex ----------------------------------------------------------------------------------------

CODEX_TOKEN = jwt(
    {
        "exp": int(NOW + 86400),
        "email": "codex@example.com",
        "https://api.openai.com/auth": {"chatgpt_account_id": "acct-1", "chatgpt_user_id": "user-1"},
    }
)


def codex_stand_in(exchange=None) -> StandIn:
    stand_in = StandIn()
    host = "auth.openai.com"
    stand_in.routes[(host, "/api/accounts/deviceauth/usercode")] = ok(
        {"user_code": "CODE-1234", "device_auth_id": "dev-auth-1", "interval": "3"}
    )
    stand_in.routes[(host, "/api/accounts/deviceauth/token")] = sequence(
        ok({}, 403), ok({"authorization_code": "auth-code-1", "code_verifier": "server-verifier"})
    )
    stand_in.routes[(host, "/oauth/token")] = exchange or ok(
        {"access_token": CODEX_TOKEN, "refresh_token": "codex-rt-1"}
    )
    return stand_in


def test_codex_device_login_twice(tmp_path: Path) -> None:
    """The second login of the same account warns that OpenAI will revoke the first."""
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "openai-codex"], codex_stand_in())
    both(tmp_path, ["auth", "add", "openai-codex", "--label", "second"], codex_stand_in())
    both(tmp_path, ["auth", "list"], StandIn())


def test_codex_exchange_refused(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "openai-codex"], codex_stand_in(ok({"error": "bad"}, 400)))
    both(tmp_path, ["auth", "add", "openai-codex"], codex_stand_in(ok({"error": "slow"}, 429, {"Retry-After": "7"})))


def test_codex_browser_falls_back_when_the_port_is_taken(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    with socket.socket() as busy:
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            busy.bind(("127.0.0.1", 1455))
        except OSError:
            pytest.skip("port 1455 is in use on this machine")
        busy.listen()
        both(tmp_path, ["auth", "add", "openai-codex", "--browser"], codex_stand_in())


def test_codex_refresh_of_an_added_login(tmp_path: Path) -> None:
    rows = [
        {
            "id": "cc0001",
            "label": "mine",
            "auth_type": "oauth",
            "priority": 0,
            "source": "manual:device_code",
            "access_token": jwt({"exp": int(NOW - 5)}),
            "refresh_token": "codex-rt-0",
            "base_url": "https://chatgpt.com/backend-api/codex",
            "request_count": 0,
        }
    ]
    prepare(tmp_path, {"home/auth.json": {"version": 1, "credential_pool": {"openai-codex": rows}}})
    stand_in = StandIn()
    stand_in.routes[("auth.openai.com", "/oauth/token")] = ok(
        {"access_token": CODEX_TOKEN, "refresh_token": "codex-rt-1"}
    )
    both(tmp_path, ["auth", "refresh", "openai-codex"], stand_in)
    dead = StandIn()
    dead.routes[("auth.openai.com", "/oauth/token")] = ok({"error": {"code": "refresh_token_reused"}}, 401)
    both(tmp_path, ["auth", "refresh", "openai-codex", "mine"], dead)


# Anthropic ------------------------------------------------------------------------------------


@pytest.mark.parametrize("pasted", ["\n", "code-without-state\n", ""])
def test_anthropic_paste_refusals(pasted: str, tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "anthropic"], StandIn(), stdin=pasted)


def live_paste(side: str, case: Path, argv: list[str], env: dict[str, str], stdin: str) -> tuple[str, str, int]:
    """Answer the authorization-code prompt with `<code>#<the state the printed URL carries>`."""

    def answer(text: str) -> str | None:
        if not text.endswith("Authorization code: "):
            return None
        url = re.search(r"https://claude\.ai/oauth/authorize\S+", text)
        assert url is not None, text
        return f"auth-code-1#{parse_qs(urlparse(url[0]).query)['state'][0]}\n"

    return drive(side, case, argv, env, answer)


def drive(side: str, case: Path, argv: list[str], env: dict[str, str], answer) -> tuple[str, str, int]:
    """Run one side, feeding stdin as *answer* asks once the output so far calls for it."""
    import os

    command, environ, cwd = base.launch(side, case, argv, env)
    proc = subprocess.Popen(
        command, env=environ, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    out = b""
    assert proc.stdout is not None and proc.stdin is not None
    while proc.poll() is None:
        chunk = os.read(proc.stdout.fileno(), 1)
        if not chunk:
            break
        out += chunk
        reply = answer(out.decode("utf-8", "replace"))
        if reply:
            proc.stdin.write(reply.encode())
            proc.stdin.flush()
    rest, err = proc.communicate(timeout=120)
    return (out + rest).decode(), err.decode(), proc.returncode


def test_anthropic_pkce_login_and_refresh(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    stand_in = StandIn()
    stand_in.routes[("platform.claude.com", "/v1/oauth/token")] = ok(
        {"access_token": "sk-ant-oat01-new", "refresh_token": "sk-ant-ort01-new", "expires_in": 3600}
    )
    both(tmp_path, ["auth", "add", "anthropic"], stand_in, live=live_paste)
    both(tmp_path, ["auth", "list", "anthropic"], StandIn())


def test_anthropic_refresh_falls_to_the_second_endpoint(tmp_path: Path) -> None:
    rows = [
        {
            "id": "aaa001",
            "label": "pkce",
            "auth_type": "oauth",
            "priority": 0,
            "source": "manual:hermes_pkce",
            "access_token": "sk-ant-oat01-old",
            "refresh_token": "sk-ant-ort01-old",
            "expires_at_ms": 1000,
            "base_url": "https://api.anthropic.com",
            "request_count": 0,
        }
    ]
    prepare(
        tmp_path,
        {
            "home/auth.json": {"version": 1, "credential_pool": {"anthropic": rows}},
            "home/config.yaml": "model:\n  provider: anthropic\n",
        },
    )
    stand_in = StandIn()
    stand_in.routes[("console.anthropic.com", "/v1/oauth/token")] = ok(
        {"access_token": "sk-ant-oat01-new", "refresh_token": "sk-ant-ort01-new", "expires_in": 3600}
    )
    sent = both(tmp_path, ["auth", "refresh", "anthropic"], stand_in)
    assert [r[1] for r in sent[1]] == ["platform.claude.com", "console.anthropic.com"]


# xAI ------------------------------------------------------------------------------------------


def xai_stand_in(token=None) -> StandIn:
    stand_in = StandIn()
    stand_in.routes[("auth.x.ai", "/.well-known/openid-configuration")] = ok(
        {"authorization_endpoint": "https://auth.x.ai/oauth2/auth", "token_endpoint": "https://auth.x.ai/oauth2/token"}
    )
    stand_in.routes[("auth.x.ai", "/oauth2/device/code")] = ok(
        {
            "device_code": "x-dev",
            "user_code": "XAI-1",
            "verification_uri": "https://accounts.x.ai/device",
            "verification_uri_complete": "https://accounts.x.ai/device?code=XAI-1",
            "expires_in": 30,
            "interval": 1,
        }
    )
    stand_in.routes[("auth.x.ai", "/oauth2/token")] = token or sequence(
        ok({"error": "authorization_pending"}, 400),
        ok(
            {
                "access_token": jwt({"exp": int(NOW + 21600), "email": "grok@example.com"}),
                "refresh_token": "x-rt-1",
                "expires_in": 21600,
                "token_type": "Bearer",
            }
        ),
    )
    return stand_in


def test_xai_device_login(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "xai-oauth", "--no-browser"], xai_stand_in())
    both(
        tmp_path,
        ["auth", "add", "grok-oauth", "--no-browser"],
        xai_stand_in(ok({"error": "access_denied", "error_description": "denied by user"}, 400)),
    )
    both(tmp_path, ["auth", "list"], StandIn())


# Qwen, MiniMax, OpenRouter --------------------------------------------------------------------


def test_qwen_adopts_the_cli_login(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "qwen-oauth"], StandIn())
    prepare(
        tmp_path,
        {
            "user/.qwen/oauth_creds.json": {
                "access_token": "qwen-a",
                "refresh_token": "qwen-r",
                "expiry_date": int(NOW * 1000) + 3600_000,
            }
        },
    )
    both(tmp_path, ["auth", "add", "qwen-oauth"], StandIn())
    both(tmp_path, ["auth", "list"], StandIn())


def minimax_stand_in(final) -> StandIn:
    stand_in = StandIn()

    def code(method: str, sent: dict[str, str], body: bytes):
        state = parse_qs(body.decode())["state"][0]
        return (
            200,
            {},
            json.dumps(
                {
                    "user_code": "MM-1",
                    "verification_uri": "https://www.minimax.io/device",
                    "expired_in": 60,
                    "interval": 2000,
                    "state": state,
                }
            ).encode(),
        )

    stand_in.routes[("api.minimax.io", "/oauth/code")] = code
    stand_in.routes[("api.minimax.io", "/oauth/token")] = sequence(ok({"status": "pending"}), final)
    return stand_in


def test_minimax_login(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    granted = ok(
        {
            "status": "success",
            "access_token": "mm-a-1",
            "refresh_token": "mm-r-1",
            "expired_in": 3600,
            "notification_message": "Welcome",
        }
    )
    both(tmp_path, ["auth", "add", "minimax-oauth", "--no-browser"], minimax_stand_in(granted))
    both(tmp_path, ["auth", "add", "minimax-oauth", "--no-browser"], minimax_stand_in(ok({"status": "error"})))
    both(tmp_path, ["auth", "list"], StandIn())
    both(tmp_path, ["auth", "status", "minimax-oauth"], StandIn())


def test_openrouter_headless_login(tmp_path: Path) -> None:
    """Over SSH OpenRouter shows the code; it is pasted on stdin."""
    prepare(tmp_path, {})
    stand_in = StandIn()
    stand_in.routes[("openrouter.ai", "/api/v1/auth/keys")] = ok({"key": "sk-or-v1-minted"})
    both(
        tmp_path,
        ["auth", "add", "openrouter", "--type", "oauth"],
        stand_in,
        env={"SSH_CLIENT": "1 2 3"},
        stdin="or-code-1\n",
    )
    refused = StandIn()
    refused.routes[("openrouter.ai", "/api/v1/auth/keys")] = ok({"error": "no"}, 403)
    both(
        tmp_path,
        ["auth", "add", "openrouter", "--type", "oauth"],
        refused,
        env={"SSH_CLIENT": "1 2 3"},
        stdin="or-code-2\n",
    )


def live_callback(path: str, query: str):
    """A run that, once the program waits for its redirect, sends the browser's redirect to it."""

    def runner(side: str, case: Path, argv: list[str], env: dict[str, str], stdin: str) -> tuple[str, str, int]:
        import threading
        import urllib.request

        sent: list[str] = []

        def answer(text: str) -> str | None:
            waiting = re.search(r"Waiting for the \w+ callback on (http://\S+)", text) or (
                "Waiting for the OpenRouter callback..." in text and re.search(r"callback_url=(\S+?)&", text))
            if not waiting or sent:
                return None
            url = re.search(r"https://\S+/(?:oauth/authorize|auth)\?\S+", text)
            assert url is not None, text
            params = parse_qs(urlparse(url[0]).query)
            target = (params.get("redirect_uri") or params.get("callback_url") or [""])[0]
            state = params.get("state", [""])[0]
            redirect = f"{target.replace('localhost', '127.0.0.1')}?{query.format(state=state)}"
            sent.append(redirect)
            threading.Timer(0.3, lambda: urllib.request.urlopen(redirect, timeout=10).read()).start()
            return None

        return drive(side, case, argv, env, answer)

    return runner


def test_codex_browser_login(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 1455)) == 0:
            pytest.skip("port 1455 is in use on this machine")
    both(tmp_path, ["auth", "add", "openai-codex", "--browser", "--no-browser"], codex_stand_in(),
         live=live_callback("/auth/callback", "code=cb-code&state={state}"))
    both(tmp_path, ["auth", "add", "openai-codex", "--browser", "--no-browser"], codex_stand_in(),
         live=live_callback("/auth/callback", "error=access_denied&error_description=nope&state={state}"))


def test_openrouter_loopback_login(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    stand_in = StandIn()
    stand_in.routes[("openrouter.ai", "/api/v1/auth/keys")] = ok({"key": "sk-or-v1-minted"})
    both(tmp_path, ["auth", "add", "openrouter", "--type", "oauth", "--no-browser"], stand_in,
         live=live_callback("", "code=or-code"))
