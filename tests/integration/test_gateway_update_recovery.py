"""A detached restart consumes only this checkout's verified, stopped gateways."""

import hashlib
import json
import os
import threading
from pathlib import Path

import psutil
import pytest
from tests.integration.test_profile_ownership import _mark

from hermes import rpc
from hermes.core.home import Home
from hermes.gateway import GatewayStart, StartOutcome, ondemand

CHECKOUT = Path(__file__).resolve().parents[2]


def record(home: Home, *, checkout: Path = CHECKOUT, **changes: object) -> Path:
    key = hashlib.sha256(os.path.normcase(str(checkout)).encode()).hexdigest()[:12]
    path = home.path / f".hermes-update-paused-gateways.{key}.json"
    token = {"resume_needed": True, "pause_id": "owed", "absorbed": ["previous"],
             "unmapped": [{"home": str(home.path), "argv": ["synthetic", "gateway", "run"]}], **changes}
    path.write_text(json.dumps({"schema": 1, "owner": {"pid": 0, "ct": None},
                                "install_root": str(checkout), "token": token}))
    return path


@pytest.fixture
def home(tmp_path: Path) -> Home:
    root = tmp_path / "root"
    root.mkdir()
    return Home.at(root)


@pytest.fixture
def launches(monkeypatch: pytest.MonkeyPatch) -> list[Home]:
    calls: list[Home] = []

    def start(home: Home) -> dict[str, str]:
        calls.append(home)
        return {"state": "ready"}

    monkeypatch.setattr(rpc, "ensure_server", start)
    return calls


def test_unrelated_checkouts_neither_launch_nor_consume_ours(home: Home, launches: list[Home]) -> None:
    other = record(home, checkout=home.path / "another-install")
    previous = other.read_bytes()
    result = ondemand.resume_paused(home, {})
    assert result.outcome is StartOutcome.NOT_RUNNING and not launches
    assert other.read_bytes() == previous


@pytest.mark.parametrize("damage", ["malformed", "invalid-token", "live", "unknown-history", "changed-checkout",
                                    "outside", "withdrawn", "marked", "folder", "linked"])
def test_doubtful_ownership_or_state_never_replays_or_discards_a_record(
        home: Home, launches: list[Home], damage: str) -> None:
    path = record(home)
    body = json.loads(path.read_text())
    if damage == "malformed":
        path.write_text("{")
    elif damage == "unknown-history":
        path.with_suffix(".retired").write_text("{")
    elif damage == "linked":
        target = home.path / "other"
        path.rename(target)
        path.symlink_to(target)
    elif damage == "folder":
        path.unlink()
        path.mkdir()
    else:
        if damage == "invalid-token":
            body["token"]["unmapped"] = "bad"
        elif damage == "live":
            body["owner"] = {"pid": os.getpid(), "ct": f"ct:{psutil.Process().create_time():.3f}"}
        elif damage == "changed-checkout":
            body["install_root"] = str(home.path / "different")
        else:
            named = home.path / "profiles" / "work"
            if damage == "outside":
                named = home.path.parent / "outside"
            if damage != "withdrawn":
                named.mkdir(parents=True)
                (named / "config.yaml").write_text("{}")
            if damage == "marked":
                _mark(home.path, "work")
            body["token"]["unmapped"][0]["home"] = str(named)
        path.write_text(json.dumps(body))
    before = path.read_bytes() if path.is_file() else None
    answer = ondemand.resume_paused(home, {})
    assert answer.outcome is StartOutcome.FAILED and not launches
    assert path.exists() and (not path.is_file() or before == path.read_bytes())


def test_failure_preserves_a_retry_and_only_success_retires_all_ids(
        home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    path = record(home)
    body = path.read_bytes()
    retired = path.with_suffix(".retired")
    retired.write_text('{"schema": 1, "ids": ["old"]}')
    answers = iter(({"state": "starting", "detail": "not yet"}, {"state": "ready"}))
    monkeypatch.setattr(rpc, "ensure_server", lambda _: next(answers))
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert path.read_bytes() == body and "owed" not in retired.read_text()
    done = ondemand.resume_paused(home, {})
    assert done.outcome is StartOutcome.RESTARTED and not path.exists()
    assert json.loads(retired.read_text()) == {"schema": 1, "ids": ["old", "owed", "previous"]}
    path.write_bytes(body)  # a crash after publishing retirement, before removing the old file
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.NOT_RUNNING


def test_service_failure_is_not_inferred_from_message_text(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    path = record(home, posix_units=[{"home": str(home.path), "kind": "systemd"}], unmapped=[])
    monkeypatch.setattr(ondemand, "start_if_installed", lambda *_: GatewayStart(StartOutcome.FAILED, ("offline",)))
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert path.exists()


def test_two_restarts_cannot_replay_the_same_pause(
        home: Home, monkeypatch: pytest.MonkeyPatch, launches: list[Home]) -> None:
    path = record(home)
    entered, release = threading.Event(), threading.Event()
    answers: list[GatewayStart] = []

    def launch(profile: Home) -> dict[str, str]:
        launches.append(profile)
        entered.set()
        assert release.wait(6)
        return {"state": "ready"}

    monkeypatch.setattr(rpc, "ensure_server", launch)

    def run() -> None:
        answers.append(ondemand.resume_paused(home, {}))

    first, second = threading.Thread(target=run), threading.Thread(target=run)
    first.start()
    try:
        assert entered.wait(2)
        second.start()
        second.join(0.5)
    finally:
        release.set()
        first.join(6)
        second.join(6)
    assert launches == [home] and not path.exists()
    assert len(answers) == 2 and sum(result.running for result in answers) == 1


def test_unconfirmed_service_start_stays_pending(
        home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway.service import systemd

    path = record(home, posix_units=[{"home": str(home.path), "kind": "systemd"}], unmapped=[])
    monkeypatch.setattr(ondemand, "start_if_installed", lambda *_: GatewayStart(StartOutcome.STARTED))
    active = False
    monkeypatch.setattr(systemd, "active", lambda *_: active)
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED and path.exists()
    active = True
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.RESTARTED and not path.exists()


def test_gateway_that_is_still_draining_cannot_be_mistaken_for_a_ready_replacement(
        home: Home, launches: list[Home]) -> None:
    path = record(home, unmapped=[{"home": str(home.path), "pid": os.getpid()}],
                  identities={str(os.getpid()): f"ct:{psutil.Process().create_time():.3f}"},
                  stop_sent=[str(os.getpid())])
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert path.exists() and not launches


def test_a_paused_profile_cannot_be_redirected_through_a_link_to_another_home(
        home: Home, launches: list[Home]) -> None:
    named = home.path / "profiles/other"
    named.mkdir(parents=True)
    (named / "config.yaml").write_text("{}")
    alias = named.with_name("work")
    alias.symlink_to(named, target_is_directory=True)
    path = record(home, profiles={"work": 123}, unmapped=[])
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert path.exists() and not launches


def test_a_replaced_pause_is_not_retired_by_the_previous_start(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    path = record(home)

    def launch(profile: Home) -> dict[str, str]:
        record(profile, pause_id="new")
        return {"state": "ready"}

    monkeypatch.setattr(rpc, "ensure_server", launch)
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert json.loads(path.read_text())["token"]["pause_id"] == "new"
    assert not path.with_suffix(".retired").exists()


def test_a_malformed_checkout_owner_stamp_cannot_release_an_active_update(
        home: Home, launches: list[Home]) -> None:
    path = record(home)
    body = json.loads(path.read_text())
    body["owner"] = {"pid": os.getpid(), "ct": "malformed"}
    path.write_text(json.dumps(body))
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert not launches and path.exists()


def test_real_detached_restart_retires_this_checkouts_pause_after_gateway_ready(tmp_path: Path) -> None:
    from tests.integration.test_gateway_ondemand import _env, _hermes, _pid, _until

    env = _env(tmp_path)
    home = Home.at(env["HERMES_HOME"])
    (home.path / "config.yaml").write_text("{}\n")
    path = record(home)
    try:
        started = _hermes(env, "gateway", "restart", "--detach")
        assert started.returncode == 0 and "✓ Gateway started on the new version" in started.stdout
        _until(lambda: _pid(home.path) is not None)
        assert "✓ Gateway is running" in _hermes(env, "gateway", "status").stdout
        assert not path.exists()
        assert json.loads(path.with_suffix(".retired").read_text())["ids"] == ["owed", "previous"]
    finally:
        _hermes(env, "gateway", "stop")


def test_handoff_after_one_profile_is_ready_leaves_the_pause_for_retry(
        home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    named = home.path / "profiles/work"
    named.mkdir(parents=True)
    (named / "config.yaml").write_text("{}")
    path = record(home, unmapped=[{"home": str(home.path)}, {"home": str(named)}])
    started = []

    def launch(profile: Home) -> dict[str, str]:
        started.append(profile)
        _mark(home.path, "work")
        return {"state": "ready"}

    monkeypatch.setattr(rpc, "ensure_server", launch)
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.FAILED
    assert path.exists() and started == [home]


def test_a_previous_container_with_our_pid_and_no_creation_time_is_stale(
        home: Home, launches: list[Home]) -> None:
    path = record(home)
    body = json.loads(path.read_text())
    body["owner"] = {"pid": os.getpid(), "ct": None}
    path.write_text(json.dumps(body))
    assert ondemand.resume_paused(home, {}).outcome is StartOutcome.RESTARTED
    assert launches == [home] and not path.exists()
