"""READ-SURFACE-DIVERGENCE, the mutation half: a read-only surface never spends or rewrites a grant.

``hermes auth list`` and ``hermes status`` read the credential store a turn would use, whatever it holds:
expired OAuth logins (Codex, xAI, Nous, Anthropic PKCE) in the pool and in the ``providers`` singletons, rows
benched with a cooldown that has elapsed or is still running, a pre-v1 ``systems`` block. Every network
request fails at once (the proxy is a closed local port), so a surface that tries to refresh fails fast,
and the failure it records is a write the test sees.

* Every grant already in the store keeps every field it had (tokens, expiry, status) with its value.
* The one write a read may make is the designed first-load migration, as in the original code: a login
  that exists only as a ``providers`` singleton gets its pool row, and rows gain their normalized fields.
  After it, reads are byte-identical: ``status`` and a second ``auth list`` change nothing.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

# `hermes auth list` and `hermes status` are not on the new tree yet; the property waits for them.
pytestmark = pytest.mark.skip(reason="hermes auth list / hermes status are not rebuilt yet")

REPO = Path(__file__).resolve().parents[2]
NOW = time.time()


def _jwt(exp: float) -> str:
    def b64(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    claims = {"exp": int(exp), "https://api.openai.com/auth": {"chatgpt_account_id": "acct-1"}}
    return f"{b64({'alg': 'none'})}.{b64(claims)}.sig"


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


ANTHROPIC_FILE = ".anthropic_oauth.json"  # stored beside auth.json, not in it
ages = st.sampled_from([-7200.0, -60.0, 3600.0])  # seconds until expiry: long expired, just expired, fresh
benches = st.sampled_from([None, -60.0, 3600.0])  # no bench, cooldown elapsed, cooldown running


def _bench(row: dict, until: float | None) -> dict:
    if until is None:
        return row
    return {**row, "last_status": "exhausted", "last_status_at": NOW - 120, "last_error_code": 429,
            "last_error_reason": "rate_limited", "last_error_message": "Rate limit exceeded",
            "last_error_reset_at": NOW + until}


@st.composite
def stores(draw) -> dict:
    store: dict = {"version": 1, "providers": {}, "credential_pool": {}}
    if draw(st.booleans()):
        exp, bench = draw(ages), draw(benches)
        tokens = {"access_token": _jwt(NOW + exp), "refresh_token": "rt-codex"}
        store["providers"]["openai-codex"] = {"tokens": tokens, "auth_mode": "chatgpt"}
        store["credential_pool"]["openai-codex"] = [_bench(
            {"id": "cx1", "label": "work", "auth_type": "oauth", "priority": 0, "source": "device_code", **tokens},
            bench)]
    if draw(st.booleans()):
        exp = draw(ages)
        store["providers"]["xai-oauth"] = {"tokens": {"access_token": _jwt(NOW + exp), "refresh_token": "rt-xai"}}
    if draw(st.booleans()):
        exp = draw(ages)
        store["providers"]["nous"] = {
            "portal_base_url": "https://portal.nousresearch.com",
            "inference_base_url": "https://inference-api.nousresearch.com/v1", "client_id": "hermes-cli",
            "access_token": "nous-at", "refresh_token": "nous-rt", "expires_at": _iso(NOW + exp),
            "agent_key": "sk-nous-agent", "agent_key_expires_at": _iso(NOW + exp)}
    if draw(st.booleans()):  # a Hermes PKCE login: the token file plus the pool row seeded from it
        exp, bench = draw(ages), draw(benches)
        tokens = {"access_token": "sk-ant-oat01-" + "a" * 40, "refresh_token": "sk-ant-ort01-" + "b" * 40,
                  "expires_at_ms": int((NOW + exp) * 1000)}
        store["credential_pool"]["anthropic"] = [_bench(
            {"id": "an1", "label": "claude", "auth_type": "oauth", "priority": 0, "source": "hermes_pkce", **tokens},
            bench)]
        store[ANTHROPIC_FILE] = {"accessToken": tokens["access_token"], "refreshToken": tokens["refresh_token"],
                                 "expiresAt": tokens["expires_at_ms"]}
    if draw(st.booleans()):
        store["credential_pool"]["openrouter"] = [
            _bench({"id": f"or{n}", "label": f"key-{n}", "auth_type": "api_key", "priority": n, "source": "manual",
                    "access_token": f"sk-or-v1-{n}{'0' * 60}", "base_url": "https://openrouter.ai/api/v1"},
                   draw(benches)) for n in range(draw(st.integers(1, 3)))]
    if draw(st.booleans()):
        store["systems"] = {"nous_portal": {"access_token": "legacy", "refresh_token": "legacy-rt"}}
    return store


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _env(home: Path) -> dict[str, str]:
    proxy = f"http://127.0.0.1:{_closed_port()}"
    env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN"))}
    return {**env, "HERMES_HOME": str(home), "HOME": str(home.parent), "PYTHONPATH": str(REPO), "NO_COLOR": "1",
            "HTTPS_PROXY": proxy, "HTTP_PROXY": proxy, "https_proxy": proxy, "http_proxy": proxy, "NO_PROXY": "",
            "no_proxy": ""}


def _digest(home: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted([*home.glob("auth.json*"), *home.glob(ANTHROPIC_FILE)])}


def _grants(store: dict) -> dict[tuple, object]:
    """Every grant in *store*, keyed by where it lives: pool rows by id, singletons by provider."""
    out: dict[tuple, object] = {("providers", p): v for p, v in (store.get("providers") or {}).items()}
    out.update({("systems", k): v for k, v in (store.get("systems") or {}).items()})
    for provider, rows in (store.get("credential_pool") or {}).items():
        for row in rows:
            out[("pool", provider, row["id"])] = {k: v for k, v in row.items() if k != "request_count"}
    return out


def _hermes(home: Path, *args: str) -> None:
    proc = subprocess.run([sys.executable, "-m", "hermes_cli.main", *args], cwd=REPO, env=_env(home),
                          capture_output=True, text=True, timeout=180, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]


@settings(max_examples=6, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(store=stores())
def test_reads_never_spend_or_rewrite_a_grant(tmp_path_factory, store):
    root = tmp_path_factory.mktemp("rs")
    home = root / "home"
    home.mkdir()
    files = {"auth.json": {k: v for k, v in store.items() if k != ANTHROPIC_FILE}}
    if ANTHROPIC_FILE in store:
        files[ANTHROPIC_FILE] = store[ANTHROPIC_FILE]
    for name, data in files.items():
        (home / name).write_text(json.dumps(data, indent=2))
        os.chmod(home / name, 0o600)
    anthropic_file = (home / ANTHROPIC_FILE).read_bytes() if ANTHROPIC_FILE in files else None
    store = files["auth.json"]

    _hermes(home, "auth", "list")
    migrated = json.loads((home / "auth.json").read_text())
    kept = _grants(migrated)
    for where, grant in _grants(store).items():  # a load may add normalized fields, never change one
        now = kept.get(where)
        assert isinstance(now, dict) and {k: now.get(k) for k in grant} == grant, (where, grant, now)

    if anthropic_file is not None:
        assert (home / ANTHROPIC_FILE).read_bytes() == anthropic_file
    settled = _digest(home)
    for args in (["status"], ["auth", "list"]):
        _hermes(home, *args)
        assert _digest(home) == settled, (args, store)
