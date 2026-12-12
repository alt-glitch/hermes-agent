"""A scripted account upgrade may move only its own guest, after the save and outside every lock."""

import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.cli.commands.auth import app_transfer, pool, status
from hermes.core import fs, units
from hermes.model.credentials import AuthStore, TokenReply, TokenRequest
from hermes.model.credentials.login import free_tier, handoff, nous
from hermes.model.credentials.oauth import Places
from hermes.model.credentials.seed import Sources
from hermes.model.credentials.signin import set_login

ORIGIN = "http://127.0.0.1:9"
ENV = {"HERMES_PORTAL_BASE_URL": ORIGIN}
GUEST = {"auth_method": "anonymous", "anon_token": "anon_scripted", "portal_base_url": ORIGIN}
ACCOUNT = {"access_token": "access_scripted", "refresh_token": "refresh_scripted", "portal_base_url": ORIGIN,
           "auth_method": "oauth_device_code"}
MOVED = TokenReply(200, json.dumps({"status": "claimed", "account_email": "tester@example.com",
                                    "connectors": {"kind": "moved", "moved_toolkits": ["github"],
                                                   "dropped_toolkits": ["google_calendar"]}}).encode())
NOW = units.epoch_seconds(1_800_000_000)


def _setup(home: Path) -> tuple[AuthStore, Places, Path]:
    site = Places(home, home, ENV)
    store = AuthStore.at(home)
    set_login(store, "nous", GUEST, active=False)
    return store, site, home / "shared/guest_handoff.json"


def _save(store: AuthStore, site: Places) -> None:
    handoff.save(store, site, store.read(), ACCOUNT, NOW, lambda: set_login(store, "nous", ACCOUNT))


def _record(path: Path) -> dict[str, object]:
    record, = json.loads(path.read_text())["records"].values()
    return record


def test_retry_survives_restart_and_only_the_matching_account_can_move_apps(tmp_path: Path) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)
    assert _record(path)["state"] == "pending"
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    sent = []

    def post(request: TokenRequest) -> TokenReply:
        assert request.url == ORIGIN + "/api/anonymous/claim"
        assert dict(request.headers)["authorization"] == "Bearer access_scripted"
        assert json.loads(request.body) == {"token": "anon_scripted"}
        assert "scripted" not in repr(request)
        assert store.read().provider_state("nous") == ACCOUNT
        sent.append("claim")
        if len(sent) == 1:
            return TokenReply(503, b'{"error":"private response"}', {"Retry-After": "90"})
        return MOVED

    def run(at: int) -> list[str]:
        views = handoff.transfer(AuthStore.at(tmp_path), site, post, lambda: units.epoch_seconds(NOW + at))
        assert "scripted" not in repr(views)
        return [line for view in views for line in app_transfer.lines(view)]

    assert "auth upgrade" in run(0)[0]
    assert "auth upgrade" in run(89)[0]
    assert len(sent) == 1
    assert _record(path)["anon_token"] == "anon_scripted"
    assert "private response" not in path.read_text()
    set_login(store, "nous", {**ACCOUNT, "refresh_token": "different", "access_token": "another"})
    assert not run(91)
    set_login(store, "nous", ACCOUNT)
    assert run(92) == ["Your apps moved to tester@example.com: GitHub.",
                       "Reconnect in tester@example.com: Google Calendar."]
    assert _record(path)["state"] == "claimed"
    assert "scripted" not in path.read_text()
    assert not run(1000) and len(sent) == 2


def test_a_second_process_cannot_claim_an_inflight_transfer_even_without_a_lock(tmp_path: Path) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)

    def concurrent() -> None:
        with store.lock(units.seconds(1)), fs.FileLock(path.with_suffix(".lock"), timeout=1):
            assert _record(path)["attempts"] == 1
        handoff.transfer(store, site, lambda _: pytest.fail("second transfer"), lambda: NOW)

    def post(request: TokenRequest) -> TokenReply:
        with ThreadPoolExecutor() as executor:
            executor.submit(concurrent).result(timeout=2)
        raise OSError("private content")

    assert handoff.transfer(store, site, post, lambda: NOW) == [handoff.Outcome("retrying")]
    assert _record(path)["attempts"] == 1


@pytest.mark.parametrize("case", ["replaced", "corrupt", "foreign", "borrowed", "portal"])
def test_upgrade_never_discards_a_different_login(tmp_path: Path, case: str) -> None:
    store, site, path = _setup(tmp_path)
    prior = store.read()
    if case == "replaced":
        set_login(store, "nous", {**GUEST, "anon_token": "anon_replaced"})
    if case == "corrupt":
        path.parent.mkdir()
        path.write_text("{unreadable")
    if case == "foreign":
        nous.write_shared({**GUEST, "anon_token": "anon_other"}, site, NOW)
    if case == "borrowed":
        home = tmp_path / "profiles/user"
        home.mkdir(parents=True)
        store, site = AuthStore.at(home), Places(home, tmp_path, ENV)
        prior = store.read()
        assert prior.borrows("nous")
    if case == "portal":
        site = Places(tmp_path, tmp_path, {"HERMES_PORTAL_BASE_URL": "https://other.invalid"})
    before = (tmp_path / "auth.json").read_bytes()
    with pytest.raises(ValueError):
        handoff.save(store, site, prior, ACCOUNT, NOW, lambda: pytest.fail("overwrote prior login"))
    assert (tmp_path / "auth.json").read_bytes() == before
    assert path.read_text() == "{unreadable" if case == "corrupt" else not path.exists()


def test_retry_through_upgrade_does_not_restart_device_flow_or_disclose_the_refusal(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)
    sent = []

    def post(request: TokenRequest) -> TokenReply:
        sent.append(request.url)
        return TokenReply(403, b'{"error":"account_locked","message":"private response"}')

    monkeypatch.setattr(app_transfer, "transport", lambda: post)
    monkeypatch.setattr(free_tier, "upgrade", lambda *a, **kw: pytest.fail("unexpected device sign in"))
    auth = pool.Auth(store, Sources(ENV, home=tmp_path), tmp_path, tmp_path)
    status.upgrade(auth, SimpleNamespace())
    status.upgrade(auth, SimpleNamespace())
    assert sent == [ORIGIN + "/api/anonymous/claim"]
    text = capsys.readouterr().out
    assert "This Nous account is locked" in text and "private response" not in text and "scripted" not in text
    assert _record(path)["anon_token"] == GUEST["anon_token"]
    assert _record(path)["state"] == "failed"
    assert store.read().provider_state("nous") == ACCOUNT


def test_a_late_failure_does_not_undo_a_transfer_after_the_lease_expires(tmp_path: Path) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)

    def late(request: TokenRequest) -> TokenReply:
        results = handoff.transfer(store, site, lambda _: MOVED, lambda: units.epoch_seconds(NOW + 31))
        assert results[0].state == "claimed"
        return TokenReply(503, b"{}")

    assert handoff.transfer(store, site, late, lambda: NOW) == [handoff.Outcome("idle")]
    assert _record(path)["attempts"] == 2 and _record(path)["state"] == "claimed"
    assert "anon_scripted" not in path.read_text()


def test_a_second_transfer_never_uses_a_stale_login(tmp_path: Path) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)
    set_login(store, "nous", {**GUEST, "anon_token": "anon_second"})
    _save(store, site)
    sent = []

    def revoke(request: TokenRequest) -> TokenReply:
        sent.append(request.url)
        store.transact(lambda document: document.pop("providers"))
        return MOVED

    assert [r.state for r in handoff.transfer(store, site, revoke, lambda: NOW)] == ["claimed", "idle"]
    assert sent == [ORIGIN + "/api/anonymous/claim"]
    assert sorted(r["state"] for r in json.loads(path.read_text())["records"].values()) == ["claimed", "pending"]


@pytest.mark.parametrize("name,value", [("attempts", True), ("next_attempt_at", {}), ("next_attempt_at", float("inf"))])
def test_malformed_retry_record_never_authorizes_a_transfer(tmp_path: Path, name: str, value: object) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)
    state = json.loads(path.read_text())
    record, = state["records"].values()
    record[name] = value
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="guest_handoff"):
        handoff.transfer(store, site, lambda _: pytest.fail("unexpected transfer"), lambda: NOW)
    assert path.read_bytes() == before


@pytest.mark.parametrize("damage", ["empty", "wrong_token", "legacy", "invalid_attempts"])
def test_an_unusable_pending_record_does_not_discard_the_login_on_a_second_save(
        tmp_path: Path, damage: str) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)
    set_login(store, "nous", GUEST, active=False)
    state = json.loads(path.read_text())
    record, = state["records"].values()
    if damage == "empty":
        record.clear()
    elif damage == "wrong_token":
        record["anon_token"] = "anon_unrelated"
    elif damage == "legacy":
        del record["account"]
    else:
        record["attempts"] = "three"
    path.write_text(json.dumps(state))
    before = (path.read_bytes(), store.path.read_bytes())
    with pytest.raises(ValueError):
        _save(store, site)
    assert (path.read_bytes(), store.path.read_bytes()) == before


def test_an_echoed_credential_cannot_be_a_display_name(tmp_path: Path) -> None:
    store, site, path = _setup(tmp_path)
    _save(store, site)
    response = {"status": "claimed", "account_email": "anon_scripted@example.com",
                "connectors": {"kind": "moved", "moved_toolkits": ["access_scripted", "unsafe\033[2J"],
                               "dropped_toolkits": ["refresh_scripted"]}}
    result, = handoff.transfer(store, site, lambda _: TokenReply(200, json.dumps(response).encode()), lambda: NOW)
    assert app_transfer.lines(result) == ["There were no free-tier apps to move."]
    assert "scripted" not in repr(result) + path.read_text()


def test_pending_transfer_uses_the_portal_date_against_its_own_clock(tmp_path: Path) -> None:
    from email.utils import formatdate

    store, site, path = _setup(tmp_path)
    _save(store, site)

    def slow_down(request: TokenRequest) -> TokenReply:
        return TokenReply(503, b"{}", {"Retry-After": formatdate(NOW + 90, usegmt=True)})

    assert handoff.transfer(store, site, slow_down, lambda: NOW)[0].state == "retrying"
    assert _record(path)["next_attempt_at"] == NOW + 90
    assert _record(path)["anon_token"] == GUEST["anon_token"]
