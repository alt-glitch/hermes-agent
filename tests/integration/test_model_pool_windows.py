"""A provider can refuse one model, a plan window, or a whole account."""

import json
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from hermes.model import Caller, ChatRequest, ModelError, RouteRequest, resolve
from hermes.model.client import _http_error
from hermes.model.credentials import AuthStore, Failure, Pool, RowStatus
from hermes.model.types import AssistantTurn, Finish, Route

FIRST, SECOND = "sk-ant-api03-one", "sk-ant-api03-two"
ENV = {"ANTHROPIC_API_KEY": FIRST, "ANTHROPIC_API_KEY_2": SECOND}
SONNET, OPUS = "claude-sonnet-4-6", "claude-opus-4-6"
CHAT = ChatRequest(({"role": "user", "content": "hello"},), ())


def route(store: AuthStore, model: str, environ: dict[str, str] = ENV) -> Route:
    return resolve(RouteRequest(provider="anthropic", model=model), environ, auth=store.read())


def decline_once(store: AuthStore, headers: dict[str, str]) -> None:
    calls: list[str] = []

    def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
        calls.append(route.api_key.reveal())
        if len(calls) == 1:
            reply = httpx.Response(429, json={"error": {"message": "too many requests"}}, headers=headers)
            raise ModelError(_http_error(reply))
        return AssistantTurn("hello", (), Finish.STOP)

    waits: list[float] = []
    def wait(_cancel: object, delay: float) -> bool:
        waits.append(delay)
        return False

    with closing(Caller(route(store, SONNET), ENV, store=store, send=send, wait=wait)) as caller:
        assert caller.complete(CHAT).text == "hello"
    assert calls == [FIRST, SECOND] and waits == []


@pytest.mark.parametrize("claim", ["five_hour", "seven_day", "seven_day_opus"])
def test_rejected_claude_plan_windows_are_not_ordinary_retry_delays(tmp_path: Path, claim: str) -> None:
    store = AuthStore.at(tmp_path)
    reset = int(time.time()) + 3600
    decline_once(store, {"Retry-After": "5", "anthropic-ratelimit-unified-status": "rejected",
                         "anthropic-ratelimit-unified-representative-claim": claim,
                         "anthropic-ratelimit-unified-reset": str(reset)})
    assert route(store, SONNET).api_key.reveal() == SECOND
    row = store.read().rows("anthropic")[0]
    if claim == "seven_day_opus":
        assert row.status is None and route(store, OPUS).api_key.reveal() == FIRST
    else:
        assert row.status is RowStatus.EXHAUSTED and row.reset_at == reset
        assert route(store, OPUS).api_key.reveal() == SECOND


def test_a_throttled_model_uses_a_second_key_across_restarts_but_others_keep_the_first(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    reset = int(time.time()) + 3600
    decline_once(store, {"x-ratelimit-reset": str(reset)})
    store = AuthStore.at(tmp_path)
    row = store.read().rows("anthropic")[0]
    assert row.status is None and row.raw["model_cooldowns"] == {SONNET: reset}
    assert row.raw["model_cooldown_kinds"] == {SONNET: "window"}
    assert route(store, SONNET).api_key.reveal() == SECOND
    assert route(store, OPUS).api_key.reveal() == FIRST
    assert FIRST not in store.path.read_text() and SECOND not in store.path.read_text()
    pool = Pool(store, "anthropic", ENV, clock=lambda: reset)
    assert pool.available(model=SONNET)[0].id == row.id
    pool.reset(row.id)
    assert route(store, SONNET).api_key.reveal() == FIRST
    assert "model_cooldowns" not in store.read().rows("anthropic")[0].raw


def test_an_environment_key_does_not_bypass_its_own_bench_or_inherit_a_previous_keys_bench(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    one = {"ANTHROPIC_API_KEY": FIRST}
    pool = Pool(store, "anthropic", one)
    pool.seed(tuple(one), "")
    row = pool.rows[0]
    document = json.loads(store.path.read_text())
    document["credential_pool"]["anthropic"][0]["model_cooldowns"] = {SONNET: time.time() + 120}
    store.path.write_text(json.dumps(document))
    assert not route(store, SONNET, one).api_key
    assert route(store, OPUS, one).api_key.reveal() == FIRST
    swapped = {"ANTHROPIC_API_KEY": SECOND}
    assert route(store, SONNET, swapped).api_key.reveal() == SECOND
    replacement = Pool(store, "anthropic", swapped)
    replacement.seed(tuple(one), "")
    pool.mark(row.id, Failure(429), model=SONNET)
    assert "model_cooldowns" not in store.read().rows("anthropic")[0].raw


def test_late_failures_merge_each_model_on_every_shared_key_without_shortening_the_window(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    now = time.time()
    first = Pool(store, "anthropic", {}, clock=lambda: now)
    row = first.add(FIRST)
    first.add(FIRST)
    first.add(SECOND)
    parallel = Pool(store, "anthropic", {}, clock=lambda: now)
    first.mark(row.id, Failure(429, reset_at=now + 7200), model=SONNET)
    parallel.mark(row.id, Failure(429, reset_at=now + 300), model=SONNET)
    parallel.mark(row.id, Failure(429, reset_at=now + 365 * 86400), model=OPUS)
    rows = store.read().rows("anthropic")
    for twin in rows[:2]:
        assert twin.raw["model_cooldowns"] == {SONNET: now + 7200, OPUS: now + 8 * 86400}
        assert twin.status is None
    assert "model_cooldowns" not in rows[2].raw


@pytest.mark.parametrize(("days", "kind", "available"), [
    (365, "", True), (7, "", False), (10, "entitlement", True), (60, "window", False),
])
def test_a_model_less_request_skips_active_windows_but_not_plan_exclusions(
        tmp_path: Path, days: int, kind: str, available: bool) -> None:
    store = AuthStore.at(tmp_path)
    one = {"DEEPSEEK_API_KEY": "sk-scripted"}
    pool = Pool(store, "deepseek", one)
    pool.seed(tuple(one), "")
    document = json.loads(store.path.read_text())
    raw = document["credential_pool"]["deepseek"][0]
    raw["model_cooldowns"] = {"deepseek-flash": time.time() + days * 86400}
    if kind:
        raw["model_cooldown_kinds"] = {"deepseek-flash": kind}
    store.path.write_text(json.dumps(document))
    pool.reload()
    assert bool(pool.available()) is available
    assert not resolve(RouteRequest(provider="deepseek", model="deepseek-chat"), one, auth=store.read()).api_key
    assert not resolve(RouteRequest(provider="deepseek", model="deepseek-reasoner"), one, auth=store.read()).api_key
    assert resolve(RouteRequest(provider="deepseek", model="deepseek-v4-pro"), one, auth=store.read()).api_key


def test_a_replaced_key_during_the_request_does_not_inherit_the_refusal(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    row = Pool(store, "anthropic", {}).add(FIRST)
    Pool(store, "anthropic", {}).add(SECOND)
    sent: list[str] = []

    def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
        sent.append(route.api_key.reveal())
        if len(sent) == 1:
            document = json.loads(store.path.read_text())
            document["credential_pool"]["anthropic"][0]["access_token"] = "replacement"
            store.path.write_text(json.dumps(document))
            reply = httpx.Response(429, json={"error": {"message": "usage limit reached"}})
            raise ModelError(_http_error(reply))
        return AssistantTurn("hello", (), Finish.STOP)

    with closing(Caller(route(store, SONNET, {}), {}, store=store, send=send, wait=lambda *_: False)) as caller:
        assert caller.complete(CHAT).text == "hello"
    assert sent == [FIRST, "replacement"]
    latest = store.read().rows("anthropic")[0]
    assert latest.id == row.id and "model_cooldowns" not in latest.raw


@pytest.mark.parametrize("status", [402, 429])
def test_an_old_session_cannot_overwrite_a_peers_rekey_while_handling_a_limit(tmp_path: Path, status: int) -> None:
    store = AuthStore.at(tmp_path)
    calls: list[str] = []
    replacement = {**ENV, "ANTHROPIC_API_KEY": "replacement"}
    reset = int(time.time()) + 7200

    def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
        calls.append(route.api_key.reveal())
        if len(calls) == 1:
            peer = Pool(store, "anthropic", replacement)
            peer.seed(("ANTHROPIC_API_KEY",), "")
            peer.mark(peer.rows[0].id, Failure(429, reset_at=reset), model=OPUS)
            message = "usage limit reached" if status == 429 else "insufficient credits"
            reply = httpx.Response(status, json={"error": {"message": message}})
            raise ModelError(_http_error(reply))
        return AssistantTurn("hello", (), Finish.STOP)

    with closing(Caller(route(store, SONNET), ENV, store=store, send=send, wait=lambda *_: False)) as caller:
        assert caller.complete(CHAT).text == "hello"
    assert calls == [FIRST, SECOND]
    assert route(store, SONNET, replacement).api_key.reveal() == "replacement"
    assert route(store, OPUS, replacement).api_key.reveal() == SECOND
    assert store.read().rows("anthropic")[0].raw["model_cooldowns"] == {OPUS: reset}


@pytest.mark.parametrize("when,strikes", [(10**400, 2), (True, 2), (90, True), (90, -1), (90, 2)])
@pytest.mark.parametrize("model", [SONNET, ""])
def test_malformed_transient_streak_starts_over_without_losing_the_refusal(
        when: object, strikes: object, model: str) -> None:
    from hermes.model.credentials.pool import Mark

    row = {"transient_at": when, "transient_strikes": strikes, "access_token": FIRST}
    record = Mark(Failure(429, message=f"Please retry {FIRST}"), model=model)
    assert record(row, 100.0)
    valid = type(when) is int and when == 90 and type(strikes) is int and strikes == 2
    assert row["transient_at"] == 100.0
    assert row["transient_strikes"] == (3 if valid else 1)
    if model:
        assert row["model_cooldowns"] == {SONNET: 400.0 if valid else 130.0}
        assert "last_status" not in row
    else:
        assert row["last_status"] == "exhausted"
        assert row["last_error_message"] == "Please retry ***"
