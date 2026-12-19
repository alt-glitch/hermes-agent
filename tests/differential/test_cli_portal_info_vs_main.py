"""`hermes portal info` (and its old name `status`) and `hermes portal tools`, differential: the stored Nous login,
the account's Tool Gateway entitlement and each category's routing, through `main` and through this build, on
generated homes. The Portal's account API is a local stand-in (an access token about to expire is not read
locally); every other request answers 503.

The machine is pinned for both sides so only the home decides a row: the browser runs on the lightpanda engine
(no Chromium lookup in the shared runtime store) and speech-to-text names a provider (whether faster-whisper is
installed differs between the two environments)."""

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_model_auth_logins_vs_main import GRANTED, both, nous_stand_in, ok
from test_model_auth_vs_main import StandIn, jwt, prepare

pytestmark = requires_main
ACCOUNT = ("portal.nousresearch.com", "/api/oauth/account")
PINNED = "stt:\n  provider: groq\n"
LIGHTPANDA = "  engine: lightpanda\n"
INVOKE = "inference:invoke cloud_agents:manage"
# Clock readings a renewal writes, not judged (as test_cli_proxy_vs_main.IGNORED).
IGNORED = frozenset({"at", "transient_at", "row_version", "request_count"})


def login(claims: dict[str, Any], *, lifetime: float = 7200, **extra: Any) -> dict[str, Any]:
    now = time.time()
    token = jwt({"exp": int(now + lifetime), "iat": int(now), "scope": INVOKE, **claims})
    return {"version": 1, "active_provider": "nous", "providers": {"nous": {
        "access_token": token, "refresh_token": "nous-rt-0", "client_id": "hermes-cli",
        "portal_base_url": "https://portal.nousresearch.com", "scope": INVOKE,
        "inference_base_url": "https://inference-api.nousresearch.com/v1", "token_type": "Bearer",
        "obtained_at": "2026-12-10T00:00:00+00:00", **extra}}}


def home(auth: dict[str, Any] | None, config: str = "", env: str = "", browser: str = "") -> dict[str, Any]:
    files: dict[str, Any] = {"home/config.yaml": f"{PINNED}browser:\n{LIGHTPANDA}{browser}{config}"}
    if auth is not None:
        files["home/auth.json"] = auth
    if env:
        files["home/.env"] = env
    return files


def pooled(*rows: dict[str, Any]) -> dict[str, Any]:
    """Nous pool rows and no login (`hermes auth add nous` with a key, or a login kept only in the pool)."""
    return {"version": 1, "providers": {}, "credential_pool": {"nous": list(rows)}}


def pool_oauth(row_id: str, priority: int, claims: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    token = jwt({"exp": int(now + 7200), "iat": int(now), "scope": INVOKE, **claims})
    return {"id": row_id, "label": f"login-{row_id}", "auth_type": "oauth", "source": "manual:device_code",
            "priority": priority, "access_token": token, "refresh_token": f"rt-{row_id}",
            "base_url": "https://inference-api.nousresearch.com/v1",
            "expires_at": datetime.fromtimestamp(now + 7200, UTC).isoformat()}


KEY_ROW = {"id": "key001", "label": "key", "auth_type": "api_key", "source": "manual", "priority": 0,
           "access_token": "nous-key-" + "1" * 8, "base_url": "https://inference-api.nousresearch.com/v1"}
POOL = {"enabled": True, "coverage": {"firecrawl": True, "fal": True, "fal-video": False, "openai-audio": False,
                                      "browser-use": False, "modal": False}}
CASES: dict[str, dict[str, Any]] = {
    "signed out": home(None),
    "signed out, nous the provider": home(None, "model:\n  provider: nous\n  default: hermes-4\n"),
    "signed out, direct keys": home(None, env="FAL_KEY=fal-1\nOPENAI_API_KEY=sk-1\nFIRECRAWL_API_KEY=fc-1\n"
                                         "BROWSER_USE_API_KEY=bu-1\n"),
    "paid access": home(login({"paid_access": True}), "model:\n  provider: nous\n  default: hermes-4\n"),
    "no paid access": home(login({"paid_access": False})),
    "free tool pool": home(login({"paid_access": False, "tool_access": POOL})),
    "paid, a vendor pinned": home(login({"paid_access": True}),
                                  "web:\n  backend: exa\nimage_gen:\n  provider: openai\n",
                                  env="EXA_API_KEY=exa-1\n"),
    "paid, legacy use_gateway": home(login({"paid_access": True}),
                                     "tts:\n  use_gateway: true\n", browser="  cloud_provider: nous\n"),
    "paid, a direct key wins": home(login({"paid_access": True}), env="FAL_KEY=fal-1\nBROWSER_USE_API_KEY=bu-1\n"),
    "paid, modal terminal": home(login({"paid_access": True}), "terminal:\n  backend: modal\n  modal_mode: auto\n"),
    "paid, managed krea image": home(login({"paid_access": True}), "image_gen:\n  provider: nous\n  model: krea-3\n"),
    "paid, a portal image model": home(login({"paid_access": True}),
                                       "image_gen:\n  provider: nous\n  model: openai/gpt-image-2-mini\n"),
    "tools turned off": home(login({"paid_access": True}), "platform_toolsets:\n  cli:\n  - terminal\n  - file\n"),
    # main b5d7a7b15d: a list-literal string (older `hermes config set`) is read as the list it spells.
    "toolsets as a list-literal string": home(login({"paid_access": True}),
                                              "platform_toolsets:\n  cli: \"['terminal', 'file']\"\n"),
    # main a18c813bd4: an unset pick with a Portal model id still goes to FAL.
    "paid, a portal model with no pick": home(login({"paid_access": True}),
                                              "image_gen:\n  model: openai/gpt-image-2-mini\n"),
    # main 5ebef93797: a guest kept for connectors is no login; with the free tier it reads as the free tier.
    "a guest kept for connectors": home(login({"paid_access": True}, auth_method="anonymous")),
    "a login kept only in the pool": home(pooled(pool_oauth("aaa001", 0, {"paid_access": True}))),
    "an inference key in the pool": home(pooled(KEY_ROW)),
    "a key and a login in the pool": home(pooled(KEY_ROW, pool_oauth("aaa002", 1, {"paid_access": True}))),
    "the free tier": home(login({"paid_access": False, "account_tier": "anonymous"}, auth_method="anonymous",
                                welcome_claim=True)),
}


@pytest.mark.parametrize("command", ["info", "status", "tools"])
@pytest.mark.parametrize("case", list(CASES))
def test_portal_reads_as_mains(tmp_path: Path, case: str, command: str) -> None:
    prepare(tmp_path, CASES[case])
    both(tmp_path, ["portal", command], StandIn())


@pytest.mark.parametrize("command", ["info", "tools"])
@pytest.mark.parametrize("payload", [
    {"paid_service_access": {"allowed": True}},
    {"paid_service_access": {"allowed": False, "paid_access": False}, "tool_access": POOL},
    {"error": "account_lookup_failed"},
], ids=["paid", "pool", "error"])
def test_an_expiring_token_asks_the_account_api(tmp_path: Path, command: str, payload: dict[str, Any]) -> None:
    """A token with under a minute left is not read locally: `main` renews the due login, then asks
    `/api/oauth/account` with the new token."""
    expires = datetime.fromtimestamp(time.time() + 30, UTC).isoformat()
    prepare(tmp_path, home(login({"paid_access": False}, lifetime=30, expires_at=expires)))
    stand_in = nous_stand_in([GRANTED])
    stand_in.routes[ACCOUNT] = ok(payload)
    sent = both(tmp_path, ["portal", command], stand_in, ignored=IGNORED)
    assert [path for _, _, path, _ in sent[1]] == ["/api/oauth/token", "/api/oauth/account"]


@pytest.mark.parametrize("command", ["info", "tools"])
def test_the_account_renewal_leaves_the_inference_key_as_main_does(tmp_path: Path, command: str) -> None:
    """A signed-in home holds an agent key (the inference token) beside the login. Renewing the login for the
    account read must leave it as `main`'s `resolve_nous_access_token` does, so the next turn sends what
    `main`'s would."""
    now = time.time()
    expires = datetime.fromtimestamp(now + 30, UTC).isoformat()
    inference = jwt({"exp": int(now + 30), "iat": int(now - 3570), "scope": INVOKE})
    stored = login({"paid_access": True}, lifetime=30, expires_at=expires, agent_key=inference,
                   agent_key_expires_at=expires, agent_key_obtained_at="2026-12-10T00:00:00+00:00")
    prepare(tmp_path, home(stored))
    stand_in = nous_stand_in([GRANTED])
    stand_in.routes[ACCOUNT] = ok({"paid_service_access": {"allowed": True}})
    both(tmp_path, ["portal", command], stand_in, ignored=IGNORED)
