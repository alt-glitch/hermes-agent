"""Recovery inside the client against real local servers: a stand-in provider that fails on cue
(`tests/e2e/failing_provider.py`), a stand-in OAuth token endpoint, and a real `auth.json`.

- A Codex login refused with 401 is refreshed once (its refresh token reaches the token endpoint
  once) and the request is sent again with the new access token.
- AC12: whatever the provider answers, each request carries a key only to the route it belongs to
  (a pooled key to the primary's endpoint and model, the fallback's key to the fallback's), and a
  later turn that returns to the primary sends exactly the primary's route again.
"""

import base64
import contextlib
import dataclasses
import json
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import failing_provider

from hermes.model import Caller, ChatRequest, ModelError, RetryPolicy, RouteRequest, fallback_chain, resolve
from hermes.model.credentials import AuthStore, TokenRequest, urllib_post

MESSAGES = ({"role": "system", "content": "You are a test agent."}, {"role": "user", "content": "hi"})
TOOLS = ({"type": "function", "function": {"name": "terminal", "description": "Run a shell command.",
                                           "parameters": {"type": "object", "properties": {}}}},)


def jwt(exp: float, marker: str) -> str:
    def part(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'exp': int(exp), 'jti': marker})}.sig"


class TokenEndpoint:
    """Hands out a new pair for each refresh token it has issued, once; records what it was sent."""

    def __init__(self) -> None:
        self.spent: list[str] = []
        self.issued = 1
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *_args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
                token = dict(pair.split("=", 1) for pair in body.split("&")).get("refresh_token", "")
                owner.spent.append(token)
                owner.issued += 1
                reply = json.dumps({"access_token": jwt(time.time() + 3600, f"a{owner.issued}"),
                                    "refresh_token": f"rt-{owner.issued}"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/oauth/token"

    def post(self, request: TokenRequest) -> Any:
        return urllib_post(dataclasses.replace(request, url=self.url))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_a_refused_codex_login_is_refreshed_once_and_the_request_sent_again(tmp_path: Path) -> None:
    stale = jwt(time.time() + 3600, "a1")
    (tmp_path / "auth.json").write_text(json.dumps({"version": 1, "providers": {"openai-codex": {
        "tokens": {"access_token": stale, "refresh_token": "rt-1"}, "auth_mode": "chatgpt"}}}))
    log = tmp_path / "requests.jsonl"
    provider = failing_provider.serve([{"status": 401, "body": {"error": {"message": "token expired",
                                                                          "code": "token_expired"}}},
                                       {"text": "hello again"}], log)
    tokens = TokenEndpoint()
    environ = {"HERMES_CODEX_BASE_URL": f"http://127.0.0.1:{provider.server_address[1]}/backend-api/codex"}
    try:
        store = AuthStore.at(tmp_path)
        route = resolve(RouteRequest(provider="openai-codex", model="gpt-5.5"), environ, auth=store.read())
        notices: list[Any] = []
        caller = Caller(route, environ, store=store, post=tokens.post, wait=lambda _c, _d: False)
        reply = caller.complete(ChatRequest(MESSAGES, TOOLS, session_id="s1"), on_notice=notices.append)
    finally:
        provider.shutdown()
        tokens.close()
    sent = [r for r in failing_provider.requests(log) if r["method"] == "POST"]
    assert reply.text == "hello again"
    assert tokens.spent == ["rt-1"]
    assert sent[0]["key"] == stale and sent[1]["key"] != stale
    assert [type(n).__name__ for n in notices] == ["Refreshed"]
    assert notices[0].text() == "🔐 Codex auth refreshed after 401. Retrying request..."
    held = json.loads((tmp_path / "auth.json").read_text())["providers"]["openai-codex"]["tokens"]
    assert held["access_token"] == sent[1]["key"] and held["refresh_token"] == "rt-2"


def test_a_resend_after_a_503_carries_the_same_affinity_as_the_first_send(tmp_path: Path) -> None:
    """Harness 27: no inference wire takes an idempotency key (`main` sends none, its SDK retries are off), so
    what a resend must keep is the conversation's affinity: a Codex request sent again after a 503 carries the
    same `session_id`, `x-client-request-id` and `prompt_cache_key` as the first, from `ChatRequest.session_id`."""
    (tmp_path / "auth.json").write_text(json.dumps({"version": 1, "providers": {"openai-codex": {
        "tokens": {"access_token": jwt(time.time() + 3600, "a1"), "refresh_token": "rt-1"},
        "auth_mode": "chatgpt"}}}))
    log = tmp_path / "requests.jsonl"
    provider = failing_provider.serve([{"status": 503, "body": {"error": {"message": "The server is overloaded"}}},
                                       {"text": "here now"}], log)
    environ = {"HERMES_CODEX_BASE_URL": f"http://127.0.0.1:{provider.server_address[1]}/backend-api/codex"}
    try:
        store = AuthStore.at(tmp_path)
        route = resolve(RouteRequest(provider="openai-codex", model="gpt-5.5"), environ, auth=store.read())
        caller = Caller(route, environ, store=store, wait=lambda _c, _d: False)
        reply = caller.complete(ChatRequest(MESSAGES, TOOLS, session_id="conv-1"))
    finally:
        provider.shutdown()
    sent = [r for r in failing_provider.requests(log) if r["method"] == "POST" and r["turn"]]
    assert reply.text == "here now"
    assert [r["status"] for r in sent] == [503, 200]
    first, second = (r["affinity"] for r in sent)
    assert first and set(first) >= {"session_id", "prompt_cache_key"}, first
    assert second == first


FAILURE = st.sampled_from([
    {"status": 429, "body": {"error": {"message": "Rate limit reached"}}},
    {"status": 402, "body": {"error": {"message": "Insufficient balance"}}},
    {"status": 401, "body": {"error": {"message": "Invalid API key"}}},
    {"status": 500, "body": {"error": {"message": "Internal server error"}}},
    {"status": 404, "body": {"error": {"message": "The model does not exist"}}},
    {"text": "fine"},
])


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(turns=st.lists(st.lists(FAILURE, min_size=1, max_size=6), min_size=1, max_size=3))
@example(turns=[[{"status": 429, "body": {"error": {"message": "Rate limit reached"}}}] * 3, [{"text": "fine"}]])
def test_every_request_carries_its_own_routes_key_and_a_restore_is_the_primary(turns: list[list[dict]]) -> None:
    """AC12: one frozen route per request; keys never cross routes; the primary comes back whole."""
    home = Path(tempfile.mkdtemp(prefix="ac12-"))
    log = home / "requests.jsonl"
    steps = [step for turn in turns for step in turn]
    server = failing_provider.serve(steps + [{"text": "fine"}] * 40, log)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    environ = {"DEEPSEEK_API_KEY": "sk-key-one", "DEEPSEEK_API_KEY_2": "sk-key-two", "DEEPSEEK_BASE_URL": url}
    config = {"fallback_providers": [{"provider": "custom", "model": "backup-model", "base_url": url,
                                      "api_key": "sk-backup"}]}
    clock = Clock()
    store = AuthStore.at(home)
    primary = resolve(RouteRequest(provider="deepseek", model="deepseek-chat"), environ, auth=store.read())
    caller = Caller(primary, environ, store=store, chain=fallback_chain(config, environ), config=config,
                    policy=RetryPolicy(3, 0), clock=clock, wait=lambda _c, _d: False)
    try:
        for _turn in turns:
            restored = caller.begin_turn()
            if restored is not None:
                assert (caller.route.provider, caller.route.model, caller.route.endpoint) == \
                    (primary.provider, primary.model, primary.endpoint)
            with contextlib.suppress(ModelError):
                caller.complete(ChatRequest(MESSAGES, TOOLS))
            clock.now += 4 * 3600   # past any cooldown: the next turn starts on the primary
    finally:
        server.shutdown()
        caller.close()
    owners = {"deepseek-flash": {"sk-key-one", "sk-key-two"}, "backup-model": {"sk-backup"}}
    for sent in (r for r in failing_provider.requests(log) if r["method"] == "POST"):
        assert sent["key"] in owners[sent["model"]], sent


def _custom(provider: Any) -> Any:
    url = f"http://127.0.0.1:{provider.server_address[1]}/v1"
    return resolve(RouteRequest(provider="custom", model="m", base_url=url, api_key="sk-1"), {})


def _stream_drop(tmp_path: Path, steps: list[dict[str, Any]], *, display: bool) -> tuple[Any, list[str], list, list]:
    """One call through a stand-in whose first answer breaks as *steps* says; what was shown and sent."""
    from hermes.model import TextDelta

    log = tmp_path / "requests.jsonl"
    provider = failing_provider.serve(steps, log)
    shown: list[str] = []
    notices: list[Any] = []
    try:
        caller = Caller(_custom(provider), {}, wait=lambda _c, _d: False)
        on_delta = (lambda d: shown.append(d.text) if isinstance(d, TextDelta) else None) if display else None
        reply = caller.complete(ChatRequest(MESSAGES, TOOLS), on_delta=on_delta, on_notice=notices.append)
    finally:
        provider.shutdown()
        provider.server_close()
    return reply, shown, failing_provider.requests(log), notices


def test_text_on_screen_is_never_streamed_twice(tmp_path: Path) -> None:
    """`main`: once text reached the reader a broken stream is not resent (it would repeat the text):
    the text that arrived is a partial reply (finish LENGTH) the turn continues from."""
    from hermes.model import Finish

    reply, shown, sent, _ = _stream_drop(tmp_path, [{"drop": "text-reset", "text": "Half an ans"},
                                                    {"text": "hello there"}], display=True)
    assert len(sent) == 1 and shown == ["Half an ans"]
    assert (reply.text, reply.finish, reply.partial, reply.tool_calls) == ("Half an ans", Finish.LENGTH, True, ())


def test_a_stream_broken_before_any_text_is_reopened_after_a_second(tmp_path: Path) -> None:
    from hermes.model import Dropped

    reply, _, sent, notices = _stream_drop(tmp_path, [{"drop": "empty"}, {"text": "hello there"}], display=True)
    assert len(sent) == 2 and reply.text == "hello there" and not reply.partial
    assert [(type(n), n.delay, n.attempt, n.attempts) for n in notices] == [(Dropped, 1.0, 1, 3)]


def test_a_call_broken_while_written_is_reopened_with_main_s_mark(tmp_path: Path) -> None:
    reply, shown, sent, _ = _stream_drop(tmp_path, [{"drop": "tool-reset", "text": "Let me"},
                                                    {"text": "hello there"}], display=True)
    assert len(sent) == 2 and reply.text == "hello there"
    assert shown == ["Let me", "\n\n⚠ Connection dropped mid tool-call; reconnecting…\n\n", "hello there"]


def test_a_clean_close_mid_answer_is_a_partial_reply_whose_call_never_runs(tmp_path: Path) -> None:
    """`main`'s clean-EOF rules: text and no finish is partial; an unclosed call is never dispatched."""
    from hermes.model import Finish
    from hermes.model.types import TruncatedCall

    reply, _, sent, _ = _stream_drop(tmp_path, [{"drop": "tool", "text": "Let me"}], display=False)
    assert len(sent) == 1
    assert (reply.text, reply.finish, reply.partial, reply.tool_calls, reply.truncated) == (
        "Let me", Finish.LENGTH, True, (), (TruncatedCall("call_1", "terminal"),))


def test_a_long_outage_with_many_retries_gives_up_with_the_providers_words(tmp_path: Path) -> None:
    """Harness item 29: `agent.api_max_retries` in the thousands against a provider that is always overloaded.
    The backoff doubles to its cap and stays there (`main`'s guard: no power past exponent 63); the call ends
    as a `ModelError` with the provider's words once the attempts are spent, never an `OverflowError` (which
    the doubling raised from the 1025th wait on)."""
    log = tmp_path / "requests.jsonl"
    provider = failing_provider.serve([{"status": 503, "body": {"error": {"message": "The server is overloaded"}}}],
                                      log)
    waits: list[float] = []
    try:
        caller = Caller(_custom(provider), {}, policy=RetryPolicy(1100, 0),
                        wait=lambda _cancel, delay: waits.append(delay) or False)
        try:
            caller.complete(ChatRequest(MESSAGES, TOOLS))
        except ModelError as error:
            failure = error
    finally:
        provider.shutdown()
        provider.server_close()
    assert "overloaded" in failure.classified.message
    assert len([r for r in failing_provider.requests(log) if r.get("stream", True)]) >= 1100
    assert len(waits) >= 1099 and max(waits) <= 60 * 1.5 and min(waits[10:]) >= 60


@settings(max_examples=300, deadline=None)
@given(attempt=st.integers(min_value=1, max_value=10**7), base=st.floats(0.0, 120.0), cap=st.floats(0.5, 14400.0),
       jitter=st.floats(0.0, 1.0))
def test_a_backoff_is_finite_and_never_past_its_cap(attempt: int, base: float, cap: float, jitter: float) -> None:
    import math
    import random

    from hermes.model.recovery import backoff

    delay = backoff(attempt, random.Random(attempt), base=base, cap=cap, jitter=jitter)
    assert math.isfinite(delay) and 0 <= delay <= cap * (1 + jitter)
