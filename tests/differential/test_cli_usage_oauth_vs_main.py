"""`hermes usage` for a ChatGPT (Codex) or Claude sign-in, through `main` and through this build, against a local
stand-in for chatgpt.com, auth.openai.com, api.anthropic.com and Anthropic's token endpoints
(`test_model_auth_vs_main.StandIn`, reached through its `sitecustomize.py` shim: only each request's destination
moves).

Compared: stdout, stderr and the exit code, `auth.json` afterwards, what reached the stand-in (method, host,
path, body), and the headers the usage request carried (the bearer, the workspace and residency the token
names, `auth.json`'s own account id over the token's). Reset times lie in the past, so both builds print
"now (...)" whatever their clocks say. No proxy is named: this build picks a request's proxy for the host it
asked for, before the shim moves it (the shim sends every outside host to the stand-in, so nothing leaves).
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import test_model_auth_vs_main as base
from main_tree import CHECKOUT, environment, requires_main, venv
from test_model_auth_logins_vs_main import NOW, both, ok, sequence
from test_model_auth_vs_main import StandIn, jwt, prepare

from hermes.services import account_usage

pytestmark = requires_main
USAGE = ("chatgpt.com", "/backend-api/wham/usage")
TOKEN_URL = ("auth.openai.com", "/oauth/token")
DIRECT = {"HTTPS_PROXY": "", "HTTP_PROXY": ""}
HEADERS = ("authorization", "accept", "user-agent", "chatgpt-account-id", "x-openai-internal-codex-residency",
           "anthropic-beta", "content-type")


def token(account: str = "acct-1", *, exp: float = NOW + 86400, residency: str | None = None) -> str:
    claims: dict[str, Any] = {"chatgpt_account_id": account, "chatgpt_user_id": "user-1"}
    if residency:
        claims["chatgpt_data_residency"] = residency
    return jwt({"exp": int(exp), "email": "codex@example.com", "https://api.openai.com/auth": claims})


LIVE = token()
RENEWED = token("acct-2", residency="eu")
PAYLOAD = {
    "plan_type": "pro_lite",
    "rate_limit": {
        "primary_window": {"used_percent": 37.4, "limit_window_seconds": 18000, "reset_at": int(NOW - 60)},
        "secondary_window": {"used_percent": 81, "limit_window_seconds": 604800,
                             "reset_at": "2026-01-02T03:04:05Z"},
    },
    "rate_limit_reset_credits": {"available_count": 2},
    "credits": {"has_credits": True, "balance": 12.5},
}


class Recorder:
    """The usage route: answers in turn (the last repeated) and keeps each side's request headers."""

    def __init__(self, *replies: Any) -> None:
        self.answers, self.headers = sequence(*replies), []

    def reset(self) -> None:
        self.answers.reset()
        self.headers.append([])

    def __call__(self, method: str, sent: dict[str, str], body: bytes):
        self.headers[-1].append({k: sent[k] for k in HEADERS if k in sent})
        return self.answers(method, sent, body)


def home(tokens: dict[str, Any], *, config: str = "") -> dict[str, Any]:
    files: dict[str, Any] = {"home/auth.json": {"version": 1, "active_provider": "openai-codex", "providers": {
        "openai-codex": {"tokens": tokens, "auth_mode": "chatgpt", "last_refresh": "2026-12-01T00:00:00Z"}}}}
    if config:
        files["home/config.yaml"] = config
    return files


def run_usage(tmp_path: Path, files: dict[str, Any], usage: Recorder, argv: tuple[str, ...] = (),
              refresh: Any = None) -> list[list[dict[str, str]]]:
    prepare(tmp_path, files)
    stand_in = StandIn()
    stand_in.routes[USAGE] = usage
    if refresh is not None:
        stand_in.routes[TOKEN_URL] = refresh
    both(tmp_path, ["usage", "--provider", "openai-codex", *argv], stand_in, env=DIRECT, ignored=frozenset({"at"}))
    main, new = usage.headers
    assert new == main
    return usage.headers


def test_windows_resets_and_credits(tmp_path: Path) -> None:
    """Session and weekly windows by their published length, two banked resets, the credit balance, the plan."""
    seen = run_usage(tmp_path, home({"access_token": LIVE, "refresh_token": "rt-1"}), Recorder(ok(PAYLOAD)))
    assert seen[1] == [{"authorization": f"Bearer {LIVE}", "accept": "application/json", "user-agent": "codex-cli",
                        "chatgpt-account-id": "acct-1"}]


def test_a_weekly_only_plan_is_labelled_weekly(tmp_path: Path) -> None:
    """`main` #65387: the weekly window alone arrives as `primary_window`; its length names it, not its place."""
    payload = {"plan_type": "plus", "rate_limit": {"primary_window": {"used_percent": 5, "limit_window_seconds": 604800,
                                                                      "reset_at": int(NOW - 5)}},
               "credits": {"has_credits": True, "unlimited": True}}
    run_usage(tmp_path, home({"access_token": LIVE, "refresh_token": "rt-1"}), Recorder(ok(payload)))


def test_the_stored_account_id_wins(tmp_path: Path) -> None:
    seen = run_usage(tmp_path, home({"access_token": RENEWED, "refresh_token": "rt-1", "account_id": "acct-stored"}),
                     Recorder(ok({"rate_limit": {}})), ("--json",))
    assert seen[1][0]["chatgpt-account-id"] == "acct-stored"
    assert seen[1][0]["x-openai-internal-codex-residency"] == "eu"


def test_a_401_renews_the_sign_in_once_and_asks_again(tmp_path: Path) -> None:
    renewed = ok({"access_token": RENEWED, "refresh_token": "rt-2", "id_token": RENEWED})
    seen = run_usage(tmp_path, home({"access_token": LIVE, "refresh_token": "rt-1"}),
                     Recorder(ok({}, 401), ok(PAYLOAD)), refresh=renewed)
    assert [h["authorization"] for h in seen[1]] == [f"Bearer {LIVE}", f"Bearer {RENEWED}"]


@pytest.mark.parametrize("refusal", [ok({"error": "invalid_grant"}, 400),
                                     ok({"error": {"code": "refresh_token_reused"}}, 401)],
                         ids=["invalid-grant", "reused"])
def test_a_refused_renewal_after_a_401(tmp_path: Path, refusal: Any) -> None:
    """The same failure line and exit code. The store differs on purpose (contracts/intended/REASONS.md): this
    build records the refused sign-in as a turn does (pair dropped, `last_auth_error`), where `main`'s usage
    read keeps the refused pair and seeds a pool row from it."""
    prepare(tmp_path, home({"access_token": LIVE, "refresh_token": "rt-1"}))
    stand_in = StandIn()
    stand_in.routes[USAGE] = ok({}, 401)
    stand_in.routes[TOKEN_URL] = refusal
    ran = {}
    with stand_in.running() as server:
        environ = {**base.network(tmp_path, server), **DIRECT}
        for side in ("main", "new"):
            ran[side] = base.run(side, tmp_path, ["usage", "--provider", "openai-codex"], environ, "")
    assert ran["new"] == ran["main"]
    assert ran["new"][1] == ("No account usage available for provider 'openai-codex': the fetch failed: "
                             "HTTPStatusError: HTTP 401 Unauthorized.\n") and ran["new"][2] == 1
    stores = {side: json.loads((tmp_path / side / "home" / "auth.json").read_text()) for side in ran}
    assert stores["main"]["providers"]["openai-codex"]["tokens"] == {"access_token": LIVE, "refresh_token": "rt-1"}
    ours = stores["new"]["providers"]["openai-codex"]
    assert ours["tokens"] == {} and ours["last_auth_error"]["relogin_required"] is True


def test_an_expired_token_is_renewed_before_asking(tmp_path: Path) -> None:
    expired = token(exp=NOW - 30)
    renewed = ok({"access_token": RENEWED, "refresh_token": "rt-2"})
    seen = run_usage(tmp_path, home({"access_token": expired, "refresh_token": "rt-1"}), Recorder(ok(PAYLOAD)),
                     refresh=renewed)
    assert [h["authorization"] for h in seen[1]] == [f"Bearer {RENEWED}"]


@pytest.mark.parametrize("answer", [ok({}, 500), ok({}, 403), ok(b"not json")], ids=["500", "403", "not-json"])
def test_a_failed_fetch(tmp_path: Path, answer: Any) -> None:
    run_usage(tmp_path, home({"access_token": LIVE, "refresh_token": "rt-1"}), Recorder(answer))


BASES = ["https://chatgpt.com/backend-api/codex", "https://chatgpt.com/backend-api/codex/", "", "  ",
         "https://codex.example.com/v1", "https://proxy.example/backend-api", "http://127.0.0.1:8080/codex"]


def test_the_usage_url_of_a_base(tmp_path: Path) -> None:
    """`main`'s PathStyle split (`_codex_backend_urls`): a `/backend-api` base asks `/wham/usage`, any other
    `/api/codex/usage`. (Through the command a base outside chatgpt.com gets no ChatGPT token in this build:
    the route keeps a sign-in's token on its own host.)"""
    script = ("import json, sys\nfrom agent.account_usage import _codex_backend_urls\n"
              "print(json.dumps([_codex_backend_urls(b)[0] for b in json.loads(sys.argv[1])]))")
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin",
           **{k: environment()[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")}}
    done = subprocess.run([str(venv() / "bin" / "python"), "-c", script, json.dumps(BASES)], env=env, cwd=CHECKOUT,
                          capture_output=True, text=True, timeout=120, check=True)
    assert [account_usage.codex_usage_url(b) for b in BASES] == json.loads(done.stdout.strip().splitlines()[-1])


# Anthropic ------------------------------------------------------------------------------------

CLAUDE = ("api.anthropic.com", "/api/oauth/usage")
CLAUDE_TOKEN = ("platform.claude.com", "/v1/oauth/token")
CLAUDE_PAYLOAD = {
    "five_hour": {"utilization": 0.42, "resets_at": "2026-01-01T00:00:00Z"},
    "seven_day": {"utilization": 81.5, "resets_at": "2026-01-03T00:00:00+00:00"},
    "seven_day_opus": {"utilization": 1, "resets_at": None},
    "seven_day_sonnet": {"utilization": None},
    "extra_usage": {"is_enabled": True, "used_credits": 3.5, "monthly_limit": 50, "currency": "EUR"},
}


def claude_home(**row: Any) -> dict[str, Any]:
    pooled = {"id": "aaa001", "label": "pkce", "auth_type": "oauth", "priority": 0, "source": "manual:hermes_pkce",
              "access_token": "sk-ant-oat01-old", "refresh_token": "sk-ant-ort01-old",
              "expires_at_ms": int((NOW + 86400) * 1000), "base_url": "https://api.anthropic.com",
              "request_count": 0, **row}
    return {"home/auth.json": {"version": 1, "credential_pool": {"anthropic": [pooled]}},
            "home/config.yaml": "model:\n  provider: anthropic\n"}


def claude_usage(tmp_path: Path, files: dict[str, Any], usage: Recorder, refresh: Any = None,
                 env: dict[str, str] | None = None) -> list[list[dict[str, str]]]:
    prepare(tmp_path, files)
    stand_in = StandIn()
    stand_in.routes[CLAUDE] = usage
    if refresh is not None:
        stand_in.routes[CLAUDE_TOKEN] = refresh
    both(tmp_path, ["usage"], stand_in, env={**DIRECT, **(env or {})})
    main, new = usage.headers
    assert new == main
    return usage.headers


def test_claude_windows_and_extra_usage(tmp_path: Path) -> None:
    """Fractions read as percents, a missing utilization skipped, extra usage in its currency."""
    seen = claude_usage(tmp_path, claude_home(), Recorder(ok(CLAUDE_PAYLOAD)))
    assert seen[1] == [{"authorization": "Bearer sk-ant-oat01-old", "accept": "application/json",
                        "user-agent": "claude-code/2.1.0", "anthropic-beta": "oauth-2025-04-20",
                        "content-type": "application/json"}]


def test_claude_401_renews_the_row_that_issued_the_token(tmp_path: Path) -> None:
    renewed = ok({"access_token": "sk-ant-oat01-new", "refresh_token": "sk-ant-ort01-new", "expires_in": 3600})
    seen = claude_usage(tmp_path, claude_home(), Recorder(ok({}, 401), ok(CLAUDE_PAYLOAD)), refresh=renewed)
    assert [h["authorization"] for h in seen[1]] == ["Bearer sk-ant-oat01-old", "Bearer sk-ant-oat01-new"]


def test_claude_401_without_refresh_material_is_reported(tmp_path: Path) -> None:
    claude_usage(tmp_path, claude_home(refresh_token=""), Recorder(ok({}, 401)))


def test_claude_401_on_an_environment_token_is_reported(tmp_path: Path) -> None:
    """A token from the environment belongs to whoever set it: it is never renewed here."""
    files = {"home/config.yaml": "model:\n  provider: anthropic\n"}
    seen = claude_usage(tmp_path, files, Recorder(ok({}, 401)), env={"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-env"})
    assert [h["authorization"] for h in seen[1]] == ["Bearer sk-ant-oat01-env"]


def test_claude_environment_token_still_answers_once_its_row_is_seeded(tmp_path: Path) -> None:
    """`auth list` seeds the environment's OAuth token as a pool row (an `oauth` row, as main types it); usage
    then reads the home with that row in it and still sends the environment's token."""
    prepare(tmp_path, {"home/config.yaml": "model:\n  provider: anthropic\n"})
    env = {**DIRECT, "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-env"}
    both(tmp_path, ["auth", "list"], StandIn(), env=env)
    stores = [json.loads((tmp_path / side / "home" / "auth.json").read_text()) for side in ("main", "new")]
    assert [row["auth_type"] for row in stores[1]["credential_pool"]["anthropic"]] == ["oauth"]
    usage = Recorder(ok(CLAUDE_PAYLOAD))
    stand_in = StandIn()   # one server per run
    stand_in.routes[CLAUDE] = usage
    both(tmp_path, ["usage"], stand_in, env=env)
    assert [[h["authorization"] for h in run] for run in usage.headers] == [["Bearer sk-ant-oat01-env"]] * 2


def pooled(**row: Any) -> dict[str, Any]:
    """A ChatGPT login kept only in the credential pool, as `hermes auth add openai-codex` leaves it (its own
    pair, source `manual:device_code`), no singleton."""
    entry = {"id": "e0aaaa", "label": "codex@example.com", "auth_type": "oauth", "source": "manual:device_code",
             "priority": 0,
             "access_token": LIVE, "refresh_token": "rt-1", "base_url": "https://chatgpt.com/backend-api/codex",
             "request_count": 0, **row}
    return {"home/auth.json": {"version": 1, "credential_pool": {"openai-codex": [entry]}}}


def test_a_pool_only_login_is_asked(tmp_path: Path) -> None:
    seen = run_usage(tmp_path, pooled(), Recorder(ok(PAYLOAD)))
    assert [h["authorization"] for h in seen[1]] == [f"Bearer {LIVE}"]


def test_a_pool_only_login_is_renewed_after_a_401(tmp_path: Path) -> None:
    renewed = ok({"access_token": RENEWED, "refresh_token": "rt-2", "id_token": RENEWED})
    seen = run_usage(tmp_path, pooled(), Recorder(ok({}, 401), ok(PAYLOAD)), refresh=renewed)
    assert [h["authorization"] for h in seen[1]] == [f"Bearer {LIVE}", f"Bearer {RENEWED}"]



def test_a_pool_whose_every_login_is_benched_says_so(tmp_path: Path) -> None:
    """Configured but unusable now (a billing bench days long): `main` says every configured credential is
    cooling down or disabled, never that none is configured (db442745f0), and asks nothing."""
    files = pooled(last_status="exhausted", last_status_at=NOW, last_error_code=402, last_error_reason="billing",
                   last_error_reset_at=NOW + 3 * 86400)
    seen = run_usage(tmp_path, files, Recorder(ok(PAYLOAD)))
    assert seen == [[], []]


def test_a_pool_whose_every_login_is_dead_says_so(tmp_path: Path) -> None:
    files = pooled(last_status="dead", last_status_at=NOW, last_error_code=401, last_error_reason="invalid_grant")
    assert run_usage(tmp_path, files, Recorder(ok(PAYLOAD))) == [[], []]


@pytest.mark.xfail(strict=True, reason="main asks the usage endpoint whether a Codex row in a 429 cooldown got its "
                   "quota back early (credential_pool_selection._codex_quota_restored_upstream) before it says the "
                   "pool is cooling down; this build waits out last_error_reset_at and asks nothing. The quota "
                   "probe is the model layer's (plans/cli-v1.md, lead item 3b).")
def test_a_pool_cooling_down_after_a_429_says_so(tmp_path: Path) -> None:
    files = pooled(last_status="exhausted", last_status_at=NOW, last_error_code=429,
                   last_error_reason="usage_limit_reached", last_error_reset_at=NOW + 3 * 86400)
    run_usage(tmp_path, files, Recorder(ok({"error": {"type": "usage_limit_reached"}}, 429)))
