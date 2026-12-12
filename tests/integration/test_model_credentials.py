"""The credential store, pool, refresh and query on real files, real locks, real child processes
and a local stand-in for the Codex token endpoint."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from tests.property.test_model_credentials_refresh import TokenServer, http_post, jwt

from hermes.core.endpoint import Endpoint
from hermes.core.fs import CorruptFile
from hermes.model.credentials import (
    AuthStore,
    CredentialKind,
    Failure,
    GrantRef,
    GrantState,
    Pool,
    RefreshUnavailable,
    RowStatus,
    SignInRequired,
    Strategy,
    TokenReply,
    TokenRequest,
    cooldown_until,
    credential_for,
    grant,
    refresh,
    urllib_post,
)

NOW = 1_800_000_000.0
OPENROUTER = Endpoint.parse("https://openrouter.ai/api/v1")
CODEX_URL = Endpoint.parse("https://chatgpt.com/backend-api/codex")
CODEX = GrantRef("openai-codex")


def write(home: Path, document: dict[str, Any]) -> Path:
    path = home / "auth.json"
    path.write_text(json.dumps(document, indent=2))
    return path


def main_shaped(access: str = "", refresh_token: str = "rt-0") -> dict[str, Any]:
    """An auth.json as `main` writes it, with fields this build does not model."""
    access = access or jwt(time.time() - 60)
    return {
        "version": 1, "active_provider": "openai-codex", "future_top_level": {"kept": True},
        "providers": {
            "openai-codex": {"tokens": {"access_token": access, "refresh_token": refresh_token, "id_token": "idt",
                                        "account_id": "acct-1"}, "last_refresh": "2026-01-01T00:00:00Z",
                             "auth_mode": "chatgpt"},
            "nous": {"access_token": "nous-at", "portal_base_url": "https://portal.nousresearch.com", "scope": "x"}},
        "credential_pool": {
            "openai-codex": [{"id": "dc0001", "label": "me@example.com", "auth_type": "oauth", "priority": 0,
                              "source": "device_code", "access_token": access, "refresh_token": refresh_token,
                              "base_url": "https://chatgpt.com/backend-api/codex", "request_count": 3}],
            "openrouter": [
                {"id": "or0001", "label": "work", "auth_type": "api_key", "priority": 0, "source": "manual",
                 "access_token": "sk-or-manual-0001", "base_url": "https://openrouter.ai/api/v1",
                 "model_cooldowns": {"x/y": NOW + 99}, "plugin_field": [1, 2], "last_status": None},
                {"id": "or0002", "label": "OPENROUTER_API_KEY", "auth_type": "api_key", "priority": 1,
                 "source": "env:OPENROUTER_API_KEY", "base_url": "https://openrouter.ai/api/v1",
                 "secret_fingerprint": "sha256:0000000000000000"}]},
        "suppressed_sources": {"anthropic": ["claude_code"]},
    }


def test_main_shaped_store_loads_and_a_status_change_touches_only_its_fields(tmp_path: Path) -> None:
    path = write(tmp_path, main_shaped())
    before = json.loads(path.read_text())
    snapshot = AuthStore.at(tmp_path).read()
    assert [r.id for r in snapshot.rows("openrouter")] == ["or0001", "or0002"]
    assert snapshot.active_provider == "openai-codex" and snapshot.suppressed("anthropic") == {"claude_code"}
    pool = Pool(AuthStore.at(tmp_path), "openrouter", {}, clock=lambda: NOW)
    assert pool.mark("or0001", Failure(402)) is not None
    after = json.loads(path.read_text())
    changed = {k for k in after["credential_pool"]["openrouter"][0]
               if after["credential_pool"]["openrouter"][0][k] != before["credential_pool"]["openrouter"][0].get(k)}
    assert changed == {"last_status", "last_status_at", "last_error_code", "cooldown_kind", "row_version"}
    for key in ("providers", "future_top_level", "suppressed_sources"):
        assert after[key] == before[key]
    assert after["credential_pool"]["openrouter"][1] == before["credential_pool"]["openrouter"][1]
    assert (path.stat().st_mode & 0o777) == 0o600 and (tmp_path / "auth.lock").exists()


def test_reads_take_no_lock_and_write_nothing(tmp_path: Path) -> None:
    path = write(tmp_path, main_shaped())
    raw = path.read_bytes()
    credential_for(AuthStore.at(tmp_path), "openai-codex", CODEX_URL, {})
    credential_for(AuthStore.at(tmp_path), "openrouter", OPENROUTER, {"OPENROUTER_API_KEY": "sk-or-env-0001"})
    assert path.read_bytes() == raw and not (tmp_path / "auth.lock").exists()


def test_a_corrupt_store_is_read_as_empty_and_never_replaced(tmp_path: Path) -> None:
    path = tmp_path / "auth.json"
    path.write_bytes(b'{"providers": {"openai-codex": ')
    assert AuthStore.at(tmp_path).read().corrupt
    with pytest.raises(CorruptFile):
        Pool(AuthStore.at(tmp_path), "openrouter", {}).add("sk-new-key-0001")
    assert path.read_bytes() == b'{"providers": {"openai-codex": '


def test_a_pre_v1_systems_file_reads_as_its_nous_login(tmp_path: Path) -> None:
    write(tmp_path, {"systems": {"nous_portal": {"access_token": "old"}}})
    snapshot = AuthStore.at(tmp_path).read()
    assert snapshot.provider_state("nous") == {"access_token": "old"} and snapshot.active_provider == "nous"


def test_writers_in_other_processes_wait_for_the_lock(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    holder = subprocess.Popen([sys.executable, "-c", (
        "import sys, time\nfrom hermes.model.credentials import AuthStore\n"
        "with AuthStore.at(sys.argv[1]).lock():\n    print('held', flush=True)\n    time.sleep(1.0)\n"),
        str(tmp_path)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    started = time.monotonic()
    Pool(store, "openrouter", {}).add("sk-waited-0001")
    assert time.monotonic() - started > 0.5
    holder.wait(10)


def test_environment_keys_seed_once_with_siblings_and_stay_removed(tmp_path: Path) -> None:
    environ = {"OPENROUTER_API_KEY": "sk-a-0000001", "OPENROUTER_API_KEY_2": "sk-b-0000002",
               "OPENROUTER_API_KEY_3": "sk-c-0000003", "OPENROUTER_API_KEY_5": "sk-skipped-0005"}
    store = AuthStore.at(tmp_path)
    pool = Pool(store, "openrouter", environ)
    assert pool.seed(("OPENROUTER_API_KEY",), "https://openrouter.ai/api/v1")
    raw = (tmp_path / "auth.json").read_bytes()
    assert not pool.seed(("OPENROUTER_API_KEY",), "https://openrouter.ai/api/v1")
    assert (tmp_path / "auth.json").read_bytes() == raw
    assert [r.source for r in pool.rows] == [f"env:OPENROUTER_API_KEY{s}" for s in ("", "_2", "_3")]
    assert b"sk-a-0000001" not in raw and pool.rows[0].secret.reveal() == "sk-a-0000001"
    second = pool.rows[1]
    pool.mark(second.id, Failure(402))
    pool.remove(second.id)
    pool.seed(("OPENROUTER_API_KEY",), "https://openrouter.ai/api/v1")
    assert "env:OPENROUTER_API_KEY_2" not in {r.source for r in pool.rows}
    assert credential_for(store, "openrouter", OPENROUTER, {"OPENROUTER_API_KEY_2": "sk-b-0000002"}) is None
    first = pool.rows[0]
    pool.mark(first.id, Failure(402))
    rotated = Pool(store, "openrouter", {**environ, "OPENROUTER_API_KEY": "sk-new-000001"})
    rotated.seed(("OPENROUTER_API_KEY",), "https://openrouter.ai/api/v1")
    assert next(r for r in rotated.rows if r.id == first.id).status is None


def test_use_counts_reach_the_store_in_batches(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    pool = Pool(store, "openrouter", {}, strategy=Strategy.LEAST_USED, flush_every=4)
    ids = [pool.add(f"sk-count-{i:04d}").id for i in range(2)]

    def on_disk() -> int:
        return sum(r.request_count for r in store.read().rows("openrouter"))

    for _ in range(3):
        pool.select()
    assert on_disk() == 0
    pool.select()
    assert on_disk() == 4
    picked = [pool.select().id for _ in range(2)]  # type: ignore[union-attr]
    assert sorted(picked) == sorted(ids)            # least used alternates between equal counts
    pool.close()
    assert on_disk() == 6


def test_cooldowns_follow_the_failure(tmp_path: Path) -> None:
    pool = Pool(AuthStore.at(tmp_path), "openrouter", {}, clock=lambda: NOW)
    a, b = (pool.add(f"sk-cool-{i:04d}").id for i in range(2))

    def until(row_id: str, failure: Failure, *, sole: bool = False) -> float | None:
        row = pool.mark(row_id, failure)
        assert row is not None
        return cooldown_until(row, sole=sole)

    assert until(a, Failure(402)) == NOW + 3600
    assert until(a, Failure(429, reset_at=NOW + 42)) == NOW + 42
    assert until(a, Failure(429), sole=True) == NOW + 30
    assert until(a, Failure(429, quota=True), sole=True) == NOW + 60
    assert until(a, Failure(401)) == NOW + 300
    assert [until(b, Failure(429)) for _ in range(4)] == [NOW + 30, NOW + 120, NOW + 300, NOW + 300]
    assert pool.mark(a, Failure(401, reason="token_revoked")).status is RowStatus.DEAD  # type: ignore[union-attr]
    assert pool.mark(a, Failure(429)).status is RowStatus.DEAD                          # type: ignore[union-attr]
    assert pool.available() == []
    pool.reset(a)
    assert [r.id for r in pool.available()] == [a]


def test_keys_go_only_to_the_origin_they_were_issued_for(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    environ = {"DEEPSEEK_API_KEY": "sk-deep-0001", "DEEPSEEK_BASE_URL": "https://proxy.example.com/v1"}
    deepseek = Endpoint.parse("https://api.deepseek.com/v1")
    assert credential_for(store, "deepseek", deepseek, environ).kind is CredentialKind.ENV  # type: ignore[union-attr]
    assert credential_for(store, "deepseek", Endpoint.parse("https://proxy.example.com/v1"), environ) is not None
    assert credential_for(store, "deepseek", Endpoint.parse("https://api.deepseek.com.evil.io/v1"), environ) is None
    assert credential_for(store, "deepseek", Endpoint.parse("http://api.deepseek.com/v1"), environ) is None
    lab = Pool(store, "custom:lab", {})
    lab.add("sk-lab-000001", base_url="https://lab.example.com/v1")
    assert credential_for(store, "custom:lab", Endpoint.parse("https://LAB.example.com/v1/"), {}) is not None
    assert credential_for(store, "custom:lab", Endpoint.parse("https://other.example.com/v1"), {}) is None
    router = Pool(store, "openrouter", {}, clock=lambda: NOW)
    first, second = router.add("sk-or-first-01").id, router.add("sk-or-second-2").id
    router.mark(first, Failure(429))
    found = credential_for(store, "openrouter", Endpoint.parse("https://eu.openrouter.ai/api/v1"), {}, now=NOW)
    assert found is not None and found.row_id == second and found.secret.reveal() == "sk-or-second-2"


@pytest.fixture
def server() -> Any:
    with TokenServer().running() as running:
        yield running


def test_a_refresh_commits_the_login_and_its_mirror_in_one_write(tmp_path: Path, server: TokenServer) -> None:
    write(tmp_path, main_shaped())
    store = AuthStore.at(tmp_path)
    due = credential_for(store, "openai-codex", CODEX_URL, {})
    assert due is not None and due.refresh_due and due.grant == CODEX
    fresh = refresh(store, CODEX, http_post(server.url))
    data = json.loads((tmp_path / "auth.json").read_text())
    login, row = data["providers"]["openai-codex"], data["credential_pool"]["openai-codex"][0]
    assert login["tokens"]["refresh_token"] == row["refresh_token"] == fresh.refresh_token == "rt-1"
    assert login["tokens"]["id_token"] == "idt" and "refresh_intent" not in login
    assert server.posts == {"rt-0": 1}
    again = credential_for(store, "openai-codex", CODEX_URL, {})
    assert again is not None and not again.refresh_due and again.secret.reveal() == fresh.access_token
    assert refresh(store, CODEX, http_post(server.url)).refresh_token == "rt-1" and server.posts == {"rt-0": 1}
    assert refresh(store, CODEX, http_post(server.url), failed_access_token="an-older-token").refresh_token == "rt-1"
    assert server.posts == {"rt-0": 1}


def test_a_refused_refresh_says_sign_in_again_in_mains_words(tmp_path: Path, server: TokenServer) -> None:
    write(tmp_path, main_shaped(refresh_token="rt-spent"))
    with pytest.raises(SignInRequired) as refused:
        refresh(AuthStore.at(tmp_path), CODEX, http_post(server.url))
    assert refused.value.code == "refresh_token_reused"
    data = json.loads((tmp_path / "auth.json").read_text())
    login, row = data["providers"]["openai-codex"], data["credential_pool"]["openai-codex"][0]
    assert "refresh_token" not in login["tokens"] and login["last_auth_error"]["relogin_required"] is True
    assert row["last_status"] == "dead" and "refresh_token" not in row
    assert credential_for(AuthStore.at(tmp_path), "openai-codex", CODEX_URL, {}) is None
    with pytest.raises(SignInRequired):
        refresh(AuthStore.at(tmp_path), CODEX, http_post(server.url))
    assert server.posts == {"rt-spent": 1}


def test_a_rate_limited_refresh_keeps_the_pair(tmp_path: Path, server: TokenServer) -> None:
    write(tmp_path, main_shaped())
    server.faults = [429]
    with pytest.raises(RefreshUnavailable):
        refresh(AuthStore.at(tmp_path), CODEX, http_post(server.url))
    login = json.loads((tmp_path / "auth.json").read_text())["providers"]["openai-codex"]
    assert login["tokens"]["refresh_token"] == "rt-0" and "refresh_intent" not in login
    assert refresh(AuthStore.at(tmp_path), CODEX, http_post(server.url)).refresh_token == "rt-1"


def test_an_unreachable_endpoint_keeps_the_pair(tmp_path: Path) -> None:
    write(tmp_path, main_shaped())
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]

    def post(request: TokenRequest) -> TokenReply:
        return urllib_post(TokenRequest(f"http://127.0.0.1:{closed}/oauth/token", request.headers, request.body, 5))

    with pytest.raises(RefreshUnavailable):
        refresh(AuthStore.at(tmp_path), CODEX, post)
    held = grant(AuthStore.at(tmp_path).read(), CODEX)
    assert held is not None and held.refresh_token == "rt-0" and not held.intent


def test_an_intent_left_by_a_dead_refresh_is_never_posted_again(tmp_path: Path, server: TokenServer) -> None:
    document = main_shaped()
    document["providers"]["openai-codex"]["refresh_intent"] = {
        "refresh_token": "sha256:" + __import__("hashlib").sha256(b"rt-0").hexdigest()[:16], "pid": 1}
    write(tmp_path, document)
    held = grant(AuthStore.at(tmp_path).read(), CODEX)
    assert held is not None and held.state(time.time(), 120) is GrantState.INTERRUPTED
    with pytest.raises(SignInRequired) as stopped:
        refresh(AuthStore.at(tmp_path), CODEX, http_post(server.url))
    assert stopped.value.code == "refresh_interrupted" and server.posts == {}
    document["providers"]["openai-codex"]["refresh_intent"]["refresh_token"] = "sha256:" + "0" * 16
    write(tmp_path, document)  # an intent for another token (an older refresh that did commit) is stale
    assert refresh(AuthStore.at(tmp_path), CODEX, http_post(server.url)).refresh_token == "rt-1"


def test_an_added_account_refreshes_its_own_row(tmp_path: Path, server: TokenServer) -> None:
    write(tmp_path, {"version": 1, "providers": {}})
    pool = Pool(AuthStore.at(tmp_path), "openai-codex", {})
    row = pool.add(jwt(time.time() - 5), source="manual:device_code", auth_type="oauth", refresh_token="rt-0",
                   base_url="https://chatgpt.com/backend-api/codex")
    found = credential_for(AuthStore.at(tmp_path), "openai-codex", CODEX_URL, {})
    assert found is not None and found.refresh_due and found.grant == GrantRef("openai-codex", row.id)
    assert refresh(AuthStore.at(tmp_path), found.grant, http_post(server.url)).refresh_token == "rt-1"
    assert AuthStore.at(tmp_path).read().provider_state("openai-codex") is None
    assert os.stat(tmp_path / "auth.json").st_mode & 0o777 == 0o600


def test_a_profile_borrows_nothing_from_a_corrupt_root_and_never_writes_it(tmp_path: Path) -> None:
    """A root store that cannot be read lends nothing, and a profile's write never replaces it
    (`main` reads it as empty and can write its own view over it: REASONS.md)."""
    root, profile = tmp_path / "root", tmp_path / "root" / "profiles" / "work"
    profile.mkdir(parents=True)
    (root / "config.yaml").write_text("{}\n")
    broken = json.dumps({"version": 1, "providers": {"nous": {"access_token": "x"}}})[:-9]
    (root / "auth.json").write_text(broken)
    store = AuthStore.at(profile)
    seen = store.read()
    assert seen.provider_state("nous") is None and not seen.pools and not seen.borrows("nous")
    store.transact(lambda document: document.setdefault("providers", {}).update({"nous": {"access_token": "t"}}))
    assert (root / "auth.json").read_text() == broken
    assert json.loads((profile / "auth.json").read_text())["providers"]["nous"] == {"access_token": "t"}


POOL_FAILURE = "credential_pool_refresh_failure"


def _reject(_: TokenRequest) -> TokenReply:
    return TokenReply(400, b'{"error":"invalid_grant"}')


def test_codex_recovery_drops_only_the_rejected_login_mirror(tmp_path: Path) -> None:
    document = main_shaped()
    rows = document["credential_pool"]["openai-codex"]
    # A separately added login can even carry the same access token with a different refresh grant.
    other = dict(rows[0], id="manual", source="manual:device_code", refresh_token="other-grant",
                 last_status="exhausted", last_error_reset_at=time.time() + 600)
    rows.append(other)
    path = write(tmp_path, document)
    with pytest.raises(SignInRequired):
        refresh(AuthStore.at(tmp_path), CODEX, _reject, reason=POOL_FAILURE)
    after = json.loads(path.read_text())
    login = after["providers"]["openai-codex"]
    assert login["last_auth_error"]["relogin_required"] is True
    assert login["tokens"] == {"account_id": "acct-1", "id_token": "idt"}
    assert after["credential_pool"]["openai-codex"] == [other]
    assert after["credential_pool"]["openrouter"] == document["credential_pool"]["openrouter"]
    assert after["suppressed_sources"] == document["suppressed_sources"]


@pytest.mark.parametrize("shared", [True, False])
def test_a_refused_manual_grant_can_only_clear_a_matching_login(tmp_path: Path, shared: bool) -> None:
    document = main_shaped()
    rows = document["credential_pool"]["openai-codex"]
    manual = dict(rows[0], id="alternate", source="manual:device_code")
    if not shared:
        manual.update(access_token="another-token", refresh_token="other-grant")
    rows.append(manual)
    path = write(tmp_path, document)
    store = AuthStore.at(tmp_path)
    with pytest.raises(SignInRequired):
        ref = GrantRef("openai-codex", store.read().rows("openai-codex")[1].id)
        refresh(store, ref, _reject, reason=POOL_FAILURE, force=True)
    after = json.loads(path.read_text())
    login = after["providers"]["openai-codex"]
    remaining = after["credential_pool"]["openai-codex"]
    assert remaining[-1]["id"] == "alternate" and remaining[-1]["last_status"] == "dead"
    if shared:
        assert len(remaining) == 1 and login["last_auth_error"]["relogin_required"] is True
    else:
        assert login == document["providers"]["openai-codex"]
        assert remaining[0] == rows[0]


@pytest.mark.parametrize("reply", [TokenReply(429, b"{}"), TokenReply(503, b"{}"), TokenReply(200, b"not JSON")])
def test_a_temporary_refresh_failure_keeps_both_copies(tmp_path: Path, reply: TokenReply) -> None:
    document = main_shaped()
    path = write(tmp_path, document)
    with pytest.raises(RefreshUnavailable):
        refresh(AuthStore.at(tmp_path), CODEX, lambda _: reply, reason=POOL_FAILURE)
    after = json.loads(path.read_text())
    assert after["providers"] == document["providers"]
    assert after["credential_pool"] == document["credential_pool"]


def test_a_401_for_an_old_bearer_does_not_spend_the_peer_rotation(tmp_path: Path) -> None:
    access = jwt(time.time() + 3600)
    path = write(tmp_path, main_shaped(access, "peer-grant"))
    before = path.read_bytes()
    held = refresh(AuthStore.at(tmp_path), CODEX, _reject, failed_access_token="older-access", force=True,
                   reason=POOL_FAILURE)
    assert held.access_token == access and held.refresh_token == "peer-grant"
    assert path.read_bytes() == before


def test_borrowed_codex_refusal_only_changes_the_grant_owner(tmp_path: Path) -> None:
    owner = write(tmp_path, main_shaped())
    child = tmp_path / "profiles" / "work"
    child.mkdir(parents=True)
    local = write(child, {"version": 1, "providers": {"nous": {"access_token": "local"}}})
    before = local.read_bytes()
    with pytest.raises(SignInRequired):
        refresh(AuthStore.at(child), CODEX, _reject, reason=POOL_FAILURE)
    root = json.loads(owner.read_text())
    assert root["credential_pool"]["openai-codex"] == []
    assert root["providers"]["openai-codex"]["last_auth_error"]["relogin_required"] is True
    assert local.read_bytes() == before


def test_xai_tier_denial_preserves_the_login_until_an_actual_grant_refusal(tmp_path: Path) -> None:
    provider = "xai-oauth"
    tokens = {"access_token": "old", "refresh_token": "synthetic"}
    login = {"tokens": tokens, "discovery": {"token_endpoint": "https://auth.x.ai/oauth2/token"}}
    row = {"id": "first", "source": "device_code", "auth_type": "oauth", **tokens}
    path = write(tmp_path, {"providers": {provider: login}, "credential_pool": {provider: [row]}})
    store = AuthStore.at(tmp_path)
    ref = GrantRef(provider)
    with pytest.raises(RefreshUnavailable):
        refresh(store, ref, lambda _: TokenReply(403, b"{}"), force=True, reason=POOL_FAILURE)
    assert json.loads(path.read_text())["credential_pool"][provider] == [row]
    assert store.read().provider_state(provider) == login
    with pytest.raises(SignInRequired):
        refresh(store, ref, _reject, force=True, reason=POOL_FAILURE)
    assert json.loads(path.read_text())["credential_pool"][provider] == []
