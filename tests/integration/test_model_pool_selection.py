"""A conversation reserves its key at dispatch, without borrowing another profile's counters."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from tests.property.test_model_credentials_refresh import jwt

from hermes.model import Caller, ChatRequest, ModelError, RouteRequest, resolve
from hermes.model.credentials import AuthStore, Failure, Pool
from hermes.model.types import AssistantTurn, Finish, Route

REQUEST = ChatRequest(({"role": "user", "content": "test"},), ())
MODEL = RouteRequest(provider="openrouter", model="test")
FIRST, SECOND = "synthetic-primary", "synthetic-secondary"


def send(route: Route, *_args: object, **_kwargs: object) -> AssistantTurn:
    return AssistantTurn(route.api_key.reveal(), (), Finish.STOP)


def pair(home: Path) -> Pool:
    pool = Pool(AuthStore.at(home), MODEL.provider, {})
    pool.add(FIRST)
    pool.add(SECOND)
    return pool


@pytest.mark.parametrize("strategy", ["round_robin", "least_used"])
def test_overlapping_conversations_read_and_record_the_pick_under_one_lock(tmp_path: Path, strategy: str) -> None:
    root = pair(tmp_path)
    config = {"credential_pool_strategies": {MODEL.provider: strategy}}
    start = threading.Barrier(6)

    def call(_: int) -> str:
        store = AuthStore.at(tmp_path)
        route = resolve(MODEL, {}, auth=store.read())
        assert route.api_key.reveal() == FIRST
        with closing(Caller(route, {}, store=store, config=config, send=send)) as caller:
            start.wait(timeout=10)
            first = caller.complete(REQUEST).text
            assert caller.complete(REQUEST).text == first
            return first

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sorted(pool.map(call, range(6))) == [FIRST] * 3 + [SECOND] * 3
    root.reload()
    assert [row.request_count for row in root.rows] == [3, 3]


def test_previews_and_explicit_options_never_charge_a_pool(tmp_path: Path) -> None:
    root = pair(tmp_path)
    for _ in range(2):
        route = resolve(MODEL, {}, auth=root.store.read())
        with closing(Caller(route, {}, store=root.store, send=send)):
            pass
    fixed = RouteRequest(provider=MODEL.provider, model=MODEL.model, api_key="fixed")
    route = resolve(fixed, {}, auth=root.store.read())
    with closing(Caller(route, {}, store=root.store, send=send)) as caller:
        assert caller.complete(REQUEST).text == "fixed"
    root.reload()
    assert all(not row.request_count for row in root.rows)


def test_a_removed_key_cannot_be_sent_by_a_caller_waiting_for_its_first_request(tmp_path: Path) -> None:
    root = pair(tmp_path)
    route = resolve(MODEL, {}, auth=root.store.read())
    with closing(Caller(route, {}, store=root.store, send=send)) as caller:
        for row in root.rows:
            root.remove(row.id)
        with pytest.raises(ModelError):
            caller.complete(REQUEST)
    assert not root.store.read().rows(MODEL.provider)


def test_borrowed_pool_keeps_its_rows_and_order_in_the_root(tmp_path: Path) -> None:
    root = pair(tmp_path)
    child = tmp_path / "profiles" / "borrower"
    child.mkdir(parents=True)
    store = AuthStore.at(child)
    before = root.store.path.read_bytes()
    config = {"credential_pool_strategies": {MODEL.provider: "round_robin"}}
    route = resolve(MODEL, {}, auth=store.read())
    with closing(Caller(route, {}, store=store, send=send, config=config)) as caller:
        assert caller.complete(REQUEST).text == FIRST
    assert not store.path.exists()
    assert root.store.path.read_bytes() == before


def test_suppressing_an_environment_key_before_dispatch_stops_an_existing_preview(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    env = {"OPENROUTER_API_KEY": FIRST}
    route = resolve(MODEL, env, auth=store.read())
    with closing(Caller(route, env, store=store, send=send)) as caller:
        pool = Pool(store, MODEL.provider, env)
        pool.remove(pool.rows[0].id)
        with pytest.raises(ModelError):
            caller.complete(REQUEST)
    assert not store.read().rows(MODEL.provider)


def test_a_cooled_key_is_not_marked_again_by_a_caller_that_never_sent_it(tmp_path: Path) -> None:
    root = pair(tmp_path)
    route = resolve(MODEL, {}, auth=root.store.read())
    with closing(Caller(route, {}, store=root.store, send=send)) as caller:
        for row in root.rows:
            root.mark(row.id, Failure(429))
        before = root.store.path.read_bytes()
        with pytest.raises(ModelError):
            caller.complete(REQUEST)
    assert root.store.path.read_bytes() == before


def test_configured_codex_override_follows_its_own_login_after_seeding_only(tmp_path: Path) -> None:

    root = AuthStore.at(tmp_path)
    request = RouteRequest(provider="openai-codex", model="gpt-5-test")
    env = {"HERMES_CODEX_BASE_URL": "http://127.0.0.1:49111/backend-api/codex"}
    token = jwt(time.time() + 3600)
    root.path.write_text(json.dumps({"providers": {"openai-codex": {
        "tokens": {"access_token": token, "refresh_token": "synthetic"}}}}))
    borrower = tmp_path / "profiles" / "borrower"
    borrower.mkdir(parents=True)
    child = AuthStore.at(borrower)
    assert not resolve(request, env, auth=child.read()).api_key
    for _ in range(2):
        route = resolve(request, env, auth=root.read())
        with closing(Caller(route, env, store=root, send=send)) as caller:
            assert caller.complete(REQUEST).text == token
    row, = root.read().rows(request.provider)
    assert row.base_url == "https://chatgpt.com/backend-api/codex"
    assert row.request_count == 2
    assert not resolve(request, env, auth=child.read()).api_key
    assert resolve(request, {}, auth=child.read()).api_key.reveal() == token


@pytest.mark.parametrize("revoked", [False, True])
def test_unwritable_selection_must_verify_an_existing_key_before_use(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revoked: bool) -> None:
    root = pair(tmp_path)
    route = resolve(MODEL, {}, auth=root.store.read())
    if revoked:
        root.remove(root.rows[0].id)

    def locked(*_args: object, **_kwargs: object) -> None:
        raise TimeoutError("simulated lock contention")

    monkeypatch.setattr(root.store, "lock", locked)
    with closing(Caller(route, {}, store=root.store, send=send)) as caller:
        if revoked:
            with pytest.raises(ModelError):
                caller.complete(REQUEST)
        else:
            assert caller.complete(REQUEST).text == FIRST
