"""Recovery inside the client: the same failure sequence at a local stand-in, through `main` and
through this tree (`hermes -z`), must make each side send the same requests in the same order
(which key, which model, streamed or not, how long it waited first) and leave the user with the
same words and exit code.

The stand-in (`tests/e2e/failing_provider.py`) answers each agent request with the next step of a
scenario. The primary is DeepSeek pointed at the stand-in through `DEEPSEEK_BASE_URL` (its keys may
go there, as `main` allows); the fallback, where one is configured, is a custom endpoint on the
same stand-in. Waits are compared loosely: both sides draw their backoff with jitter, so a wait
matches when both are immediate or both fall within 60%..165% of each other.
Record the duration each client requested at the point it starts to wait.
A sliced interruptible sleep is a single decision. Match it to its own pair of requests and require
the elapsed time to cover it. A busy worker may add time to that interval.

Not covered here: OAuth refresh on 401 (main's token endpoints are fixed URLs; the integration
test `test_model_recovery.py` drives the rewrite's refresh against a stand-in token endpoint), and
the recovery cycles past the first (main waits 15/30/60/60/60 s; one cycle is compared).
"""

import base64
import itertools
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import distributions
from pathlib import Path
from typing import Any

import pytest
from main_tree import environment, hermes, requires_main
from test_model_auth_vs_main import SHIM, same_but_clock
from tests.e2e import failing_provider

pytestmark = requires_main

@dataclass(frozen=True)
class Case:
    """One scripted provider behavior. `auth` is the `auth.json` both homes start from and `tokens`
    the token endpoint's script (both route the providers' fixed token URLs here through the shim);
    `runs` is how many `-z` conversations run one after the other on the same home; `seconds` the
    tolerance for the bench lengths (`last_error_reset_at`) the two programs store."""

    config: str
    env: str
    steps: list[dict[str, Any]]
    auth: dict[str, Any] | None = None
    tokens: list[dict[str, Any]] | None = None
    runs: int = 1
    # An intended difference (`contracts/intended/REASONS.md`): (requests `main` sends, requests this build
    # sends, how this build's words begin); the exit code is still `main`'s.
    intended: tuple[int, int, str] | None = None


PRIMARY = "model:\n  provider: deepseek\n  default: deepseek-chat\n"
FALLBACK = ("fallback_providers:\n  - provider: custom\n    model: backup-model\n    base_url: $URL\n"
            "    api_key: sk-backup-key-9\n")
ONE_KEY = "DEEPSEEK_API_KEY=sk-key-one-0001\nDEEPSEEK_BASE_URL=$URL\n"
TWO_KEYS = ONE_KEY + "DEEPSEEK_API_KEY_2=sk-key-two-0002\n"
NO_CYCLES = "agent:\n  auto_recovery_cycles: 0\n"
OK = {"text": "hello there"}
LIMITED = {"status": 429, "body": {"error": {"message": "Rate limit reached for requests", "type": "rate_limit_error"}}}
BROKE = {"status": 402, "body": {"error": {"message": "Insufficient balance"}}}
REFUSED = {"status": 401, "body": {"error": {"message": "Authentication Fails, Your api key is invalid",
                                             "type": "authentication_error"}}}
DOWN = {"status": 500, "body": {"error": {"message": "Internal server error"}}}
MISSING = {"status": 404, "body": {"error": {"message": "The model `deepseek-flash` does not exist"}}}

type Scenario = Case | tuple[str, str, list[dict[str, Any]]] | Callable[[], Case]
SCENARIOS: dict[str, Scenario] = {
    "429 twice, two keys: retry once, then the second key": (PRIMARY, TWO_KEYS, [LIMITED, LIMITED, OK]),
    "402, two keys: the second key at once": (PRIMARY, TWO_KEYS, [BROKE, OK]),
    "401 on an API key, two keys: the second key at once": (PRIMARY, TWO_KEYS, [REFUSED, OK]),
    "429 with Retry-After on the only key: wait what it says": (
        PRIMARY, ONE_KEY, [{**LIMITED, "headers": {"Retry-After": "3"}}, OK]),
    "429 every time on the only key: three attempts, then the words": (PRIMARY + NO_CYCLES, ONE_KEY, [LIMITED]),
    "402 on the only key: billing words at once": (PRIMARY, ONE_KEY, [BROKE]),
    "401 on the only key: the key's words at once": (PRIMARY, ONE_KEY, [REFUSED]),
    "500 three times: a non-streamed probe, backoff, then success": (PRIMARY, ONE_KEY, [DOWN, DOWN, DOWN, OK]),
    "500 every time: three attempts, then the words": (PRIMARY + NO_CYCLES, ONE_KEY, [DOWN]),
    "500 past the attempts: one recovery cycle, then success": (
        PRIMARY + "agent:\n  auto_recovery_cycles: 1\n", ONE_KEY, [DOWN] * 5 + [OK]),
    "429 with a fallback: switch at once": (PRIMARY + FALLBACK, ONE_KEY, [LIMITED, OK]),
    "401 with a fallback: switch at once": (PRIMARY + FALLBACK, ONE_KEY, [REFUSED, OK]),
    "404 with a fallback: switch at once": (PRIMARY + FALLBACK, ONE_KEY, [MISSING, OK]),
    "500 with a fallback: the attempts first": (PRIMARY + FALLBACK, ONE_KEY, [DOWN, DOWN, DOWN, OK]),
    "400 refusing stream_options: the same request without it": (PRIMARY, ONE_KEY, [
        {"status": 400, "body": {"error": {"message": "Unrecognized request argument supplied: stream_options"}}}, OK]),
    "connection reset before an answer: backoff, then success": (PRIMARY, ONE_KEY, [{"drop": "reset"}, OK]),
    "connection reset every time: the attempts, a fresh connection after 6 s, the attempts again, then the words": (
        PRIMARY + NO_CYCLES, ONE_KEY, [{"drop": "reset"}]),
    "a stream closed before any event: reopened after 1 s": (PRIMARY, ONE_KEY, [{"drop": "empty"}, OK]),
    "a stream reset while a call is written: reopened after 1 s": (
        PRIMARY, ONE_KEY, [{"drop": "tool-reset", "text": "Let me"}, OK]),
}



def jwt(claims: dict[str, Any]) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


NOW = time.time()
CODEX_CLAIMS = {"exp": int(NOW + 86400), "email": "me@example.com",
                "https://api.openai.com/auth": {"chatgpt_account_id": "acct", "chatgpt_user_id": "u1"}}
CODEX_OLD, CODEX_NEW = jwt({**CODEX_CLAIMS, "jti": "old"}), jwt({**CODEX_CLAIMS, "jti": "new"})
CODEX = "model:\n  provider: openai-codex\n  default: gpt-6-sol\n"
CODEX_ENV = "HERMES_CODEX_BASE_URL=$ORIGIN/backend-api/codex\n"
CODEX_AUTH = {"version": 1, "active_provider": "openai-codex", "providers": {"openai-codex": {
    "tokens": {"access_token": CODEX_OLD, "refresh_token": "rt-codex-1"}, "auth_mode": "chatgpt",
    "last_refresh": "2026-12-01T00:00:00Z"}}}
CODEX_EXPIRED = {"status": 401, "body": {"error": {
    "message": "Provided authentication token is expired. Please try signing in again.", "type": None,
    "code": "token_expired", "param": None}}}
CODEX_RENEWED = {"status": 200, "body": {"access_token": CODEX_NEW, "refresh_token": "rt-codex-2",
                                         "id_token": jwt(CODEX_CLAIMS)}}
GRANT_GONE = {"status": 400, "body": {"error": "invalid_grant",
                                      "error_description": "Refresh token is invalid or expired."}}
CODEX_SPENT = {"status": 429, "body": {"error": {"type": "usage_limit_reached",
                                                 "message": "The usage limit has been reached",
                                                 "plan_type": "plus", "resets_in_seconds": 30995}},
               "clock": {"body.resets_at": ["epoch", 30995]}}

XAI = "model:\n  provider: xai-oauth\n  default: grok-4.6\n"
XAI_TOKEN = jwt({"exp": int(NOW + 21600), "email": "grok@example.com"})
XAI_AUTH = {"version": 1, "active_provider": "xai-oauth", "providers": {"xai-oauth": {
    "tokens": {"access_token": XAI_TOKEN, "refresh_token": "rt-xai-1", "token_type": "Bearer"},
    "auth_mode": "oauth_device_code", "last_refresh": "2026-12-01T00:00:00Z",
    "base_url": "https://cli-chat-proxy.grok.com/v1"}}}

NOUS = "model:\n  provider: nous\n  default: deepseek/deepseek-v4.1-flash\n"
NOUS_ENV = "NOUS_INFERENCE_BASE_URL=$URL\n"
NOUS_EXPIRED = {"status": 401, "body": {"error": {"message": "Invalid or expired token",
                                                  "type": "invalid_request_error", "code": "invalid_api_key"}}}


def nous_case(steps: list[dict[str, Any]], *, config: str = "", renew: bool | None = None,
              age: int = 0) -> Case:
    """Both processes get the same grant. Mint it here, since a long shard can spend the
    initial half-hour before this pair starts and make main refresh ahead of the tested reply.
    """
    now = time.time()
    issued = now - age
    claims = {"scope": "inference:invoke", "email": "n@example.com"}
    token = jwt({"exp": int(issued + 3600), "iat": int(issued - 60), **claims, "jti": "old"})
    auth = {"version": 1, "active_provider": "nous", "providers": {"nous": {
        "access_token": token, "refresh_token": "rt-nous-1", "client_id": "hermes-cli",
        "portal_base_url": "https://portal.nousresearch.com", "scope": "inference:invoke",
        "inference_base_url": "$ORIGIN/v1", "token_type": "Bearer",
        "obtained_at": datetime.fromtimestamp(issued - 60, UTC).isoformat(),
        "expires_at": "2099-01-01T00:00:00+00:00", "agent_key": token}}}
    tokens = None
    if renew is not None:
        fresh = jwt({"exp": int(now + 3600), "iat": int(now - 60), **claims, "jti": "new"})
        tokens = [{"status": 200, "body": {"access_token": fresh, "refresh_token": "rt-nous-2",
                                          "token_type": "Bearer", "expires_in": 3600,
                                          "scope": "inference:invoke", "inference_base_url": "$ORIGIN/v1"}}
                  if renew else GRANT_GONE]
    return Case(NOUS + config, NOUS_ENV, steps, auth, tokens)


THREE_KEYS = TWO_KEYS + "DEEPSEEK_API_KEY_3=sk-key-three-0003\n"
RESET_HOUR = {**LIMITED, "clock": {"x-ratelimit-reset": ["epoch_ms", 3600]}}


WAITS = """
import json as _json, os as _os, threading as _threading, time as _time
_log = _os.environ.get("HERMES_TEST_WAITS")
if _log:
    import sys as _sys
    open(_log, "a").close()

    # The old client polls for interruption. Count the full delay once, at the first
    # sleep of each deadline, including stream reopenings that never reach agent.log.
    _slices = {
        "interruptible_backoff_sleep": ("wait_time", "sleep_end"),
        "_wait_stream_retry_backoff": ("delay", "deadline"),
        "_interruptible_wait": ("seconds", "deadline"),
    }
    _seen = _threading.local()

    def _note(seconds):
        frame = _sys._getframe(2)
        code = frame.f_code
        source = code.co_filename.replace(_os.sep, "/")
        if code.co_name in _slices and "/agent/" in source:
            duration, end = _slices[code.co_name]
            key = code, frame.f_locals[end]
            if key == getattr(_seen, "last", None):
                return
            _seen.last = key
            seconds = frame.f_locals[duration]
        elif not source.endswith(("hermes/model/cancel.py", "agent/agent_runtime_helpers.py")):
            # In particular, chat_completion_helpers also waits on a heartbeat timer.
            return
        if seconds is not None and seconds >= 0.5:
            with open(_log, "a") as out:
                entry = {"at": _time.monotonic(), "wait": float(seconds), "by": code.co_filename}
                out.write(_json.dumps(entry) + "\\n")

    _event_wait, _sleep = _threading.Event.wait, _time.sleep

    def _wait(self, timeout=None):
        _note(timeout)
        return _event_wait(self, timeout)

    def _slept(seconds):
        _note(seconds)
        return _sleep(seconds)

    _threading.Event.wait, _time.sleep = _wait, _slept
"""


def _anthropic_site() -> str:
    """Main's optional anthropic extra. Only its subprocess sees these extra site directories."""
    extra = os.environ.get("HERMES_MAIN_ANTHROPIC_SITE", "")
    paths = [p for p in (environment()["PYTHONPATH"] + os.pathsep + extra).split(os.pathsep) if p]
    found: dict[str, str] = {}
    for package in distributions(path=paths):
        found.setdefault(package.name.lower().replace("_", "-"), package.version)
    if "anthropic" not in found and not extra:
        pytest.skip("main needs its optional anthropic==0.125.0 extra (HERMES_MAIN_ANTHROPIC_SITE)")
    assert found.get("anthropic") == "0.125.0"
    assert found.get("docstring-parser") == "0.18.0"
    return extra


def _environ(side: str, root: Path, home: Path, work: Path, stand_in: str, shim: bool) -> dict[str, str]:
    environ = dict(os.environ, HERMES_HOME=str(home), HOME=str(root / side), TZ="UTC", NO_COLOR="1", TERM="dumb",
                   HERMES_NO_UPDATE_CHECK="1")
    folder = root / side / "shim"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sitecustomize.py").write_text(WAITS + (SHIM if shim else ""))
    environ["HERMES_TEST_WAITS"] = str(root / side / "waits.jsonl")
    paths: list[str] = [str(folder)]
    if shim:
        # No dead proxy as a net: `main` builds its inference client with the environment's proxy
        # explicitly, so a proxy would also catch the requests the shim moved to this machine.
        environ["HERMES_TEST_STANDIN"] = stand_in
        for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
            environ.pop(name, None)
    if side == "main":
        found = environment()
        environ.update({k: v for k, v in found.items() if k != "HERMES_HOME"})
        paths.append(found["PYTHONPATH"])
    else:
        environ.pop("PYTHONPATH", None)
    if paths:
        environ["PYTHONPATH"] = ":".join(paths)
    return environ


def run(side: str, root: Path, case: Case) -> dict[str, Any]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    site = _anthropic_site() if side == "main" and case.config == ANTHROPIC else ""
    server = failing_provider.serve(case.steps, log, case.tokens)
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    url = f"{origin}/v1"
    (home / "config.yaml").write_text(case.config.replace("$URL", url))
    (home / ".env").write_text(case.env.replace("$URL", url).replace("$ORIGIN", origin))
    if case.auth is not None:
        (home / "auth.json").write_text(json.dumps(case.auth, indent=2).replace("$ORIGIN", origin))
    environ = _environ(side, root, home, work, origin, shim=case.auth is not None)
    environ.pop("HERMES_MAIN_ANTHROPIC_SITE", None)
    if site:
        environ["PYTHONPATH"] += os.pathsep + site
    argv = [str(hermes())] if side == "main" else [str(Path(sys.executable).parent / "hermes")]
    outputs: list[tuple[int, str]] = []
    starts: list[int] = []                         # the first turn request of each run
    try:
        for _ in range(case.runs):
            starts.append(sum(1 for r in failing_provider.requests(log) if r["method"] == "POST" and r["turn"]))
            proc = subprocess.run([*argv, "-z", "hi"], env=environ, cwd=work, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=600)
            outputs.append((proc.returncode, proc.stdout.strip()))
            _stop_gateways(home)
    finally:
        server.shutdown()
        server.server_close()
        _stop_gateways(home)
    logged = failing_provider.requests(log)
    sent = [r for r in logged if r["method"] == "POST" and r["turn"]]
    # Waits within a run; the time between runs is each program's start-up, not recovery.
    decisions = decided_waits(side, root / side / "waits.jsonl")
    # CLOCK_MONOTONIC is one clock for every process on the machine; the wall clock here steps back now and then.
    gaps = [retry_gap(earlier["mono"], later["mono"], decisions)
            for i, (earlier, later) in enumerate(itertools.pairwise(sent)) if i + 1 not in starts]
    written = home / "auth.json"
    stored = json.loads(written.read_text().replace(origin, "$ORIGIN")) if written.exists() else None
    if case.config == ANTHROPIC:
        assert [(r["key"], r["model"], r["status"]) for r in sent] == [
            ("sk-ant-api03-one", "claude-sonnet-4-6", 429),
            ("sk-ant-api03-two", "claude-sonnet-4-6", 200),
        ]
        assert isinstance(stored, dict)
        _compare_model_reset(stored, sent[0]["at"])
    return {"exit": outputs[-1][0], "stdout": outputs[-1][1], "outputs": outputs, "gaps": gaps,
            "sent": [(r["key"], r["model"], r["stream"], r["stream_options"], r["status"], r["client"]) for r in sent],
            "tokens": [(r["host"], r["path"], r["grant"], r["refresh_token"], r["status"])
                       for r in logged if r.get("token")],
            "auth": stored}


def _compare_model_reset(document: dict[str, Any], received: float) -> None:
    """Check each side's exact scripted reset, then compare the same duration in the two stores.
    The ISO response header has whole seconds. Main round-trips through a relative wait, so
    arithmetic across its two clock readings can introduce microseconds.
    """
    first, second = document["credential_pool"]["anthropic"]
    model = "claude-sonnet-4-6"
    assert first["model_cooldown_kinds"] == {model: "window"}
    assert first.get("last_status") is None and not second.get("model_cooldowns")
    until = first["model_cooldowns"][model]
    assert abs(until - (int(received) + 3600)) < 0.001
    first["model_cooldowns"][model] = round(until) - int(received)


def test_model_reset_must_match_the_header_of_the_refusal() -> None:
    model = "claude-sonnet-4-6"
    row = {"model_cooldown_kinds": {model: "window"}, "model_cooldowns": {model: 3700.000001}}
    auth = {"credential_pool": {"anthropic": [row, {}]}}
    with pytest.raises(AssertionError):
        _compare_model_reset(auth, 101.5)
    _compare_model_reset(auth, 100.5)
    assert row["model_cooldowns"][model] == 3600


def decided_waits(side: str, recorded: Path) -> list[tuple[float, float]]:
    """Exclude unrelated monitoring and gateway threads in both clients."""
    sources = ("hermes/model/cancel.py",) if side == "ours" else (
        "agent/agent_runtime_helpers.py", "agent/chat_completion_helpers.py",
        "agent/turn_recovery.py", "agent/credential_auth_recovery.py",
    )
    found = []
    for line in recorded.read_text().splitlines():
        entry = json.loads(line)
        if entry["by"].replace(os.sep, "/").endswith(sources):
            found.append((entry["at"], entry["wait"]))
    return sorted(found)


@dataclass(frozen=True)
class RetryGap:
    elapsed: float
    waits: tuple[float, ...]


def retry_gap(start: float, end: float, decisions: list[tuple[float, float]]) -> RetryGap:
    pending = [(at, wait) for at, wait in decisions if start <= at < end]
    # Time spent initializing the client before a decision cannot pay for a skipped wait.
    for (at, wait), (following, _) in itertools.pairwise([*pending, (end, 0.0)]):
        assert following - at >= 0.9 * wait, f"retried after {following - at:.3f}s of a {wait}s delay"
    return RetryGap(end - start, tuple(wait for _, wait in pending))


def same_waits(main: list[RetryGap], ours: list[RetryGap]) -> bool:
    if len(main) != len(ours):
        return False
    for left, right in zip(main, ours, strict=True):
        if len(left.waits) != len(right.waits):
            return False
        if any(gap.elapsed < 0.9 * sum(gap.waits) for gap in (left, right)):
            return False
        if not all(same_wait(m, o) for m, o in zip(left.waits, right.waits, strict=True)):
            return False
    return True


def test_a_delay_must_precede_the_correct_request_and_actually_elapse() -> None:
    fast, retry = RetryGap(0.04, ()), RetryGap(2.13, (2.0,))
    assert not same_waits([fast, retry], [retry, fast])
    assert not same_waits([fast], [RetryGap(0.04, (2.0,))])
    assert not same_waits([retry], [RetryGap(2.13, ())])
    assert not same_waits([retry], [RetryGap(2.13, (1.0,))])
    assert not same_waits([RetryGap(0.04, (2.0,))], [RetryGap(0.04, (2.0,))])
    assert same_waits([retry], [retry_gap(10, 15, [(9, 1.0), (11, 2.0), (15, 1.0)])])
    with pytest.raises(AssertionError, match="retried after"):
        retry_gap(10, 15, [(14.98, 2.0)])


def _stop_gateways(home: Path) -> None:
    """`main`'s `-z` leaves a gateway behind (`--idle-exit`); stop the one serving this home."""
    marker = f"HERMES_HOME={home}".encode() + b"\0"
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker in Path(f"/proc/{pid}/environ").read_bytes():
                os.kill(int(pid), signal.SIGTERM)
        except OSError:
            continue


def same_wait(main: float, ours: float) -> bool:
    if main < 0.5 or ours < 0.5:
        return main < 0.5 and ours < 0.5
    return 0.6 <= ours / main <= 1.65


# Clock readings: compared as lengths from the moment the row was benched (`last_status_at`), within a few
# seconds; the rest of each document as data. Ids a run mints are compared by position.
CLOCK_KEYS = {"updated_at", "last_status_at", "last_refresh", "obtained_at", "status_cleared_at", "transient_at",
              "agent_key_obtained_at", "expires_at", "agent_key_expires_at", "at", "expires_in", "agent_key_expires_in"}
BENCH_KEYS = {"last_error_reset_at"}
# Not recovery's to judge: `request_count` counts picks (`main` picks several times per process, at start-up and per
# client it builds), `row_version` is the store's per-row write counter (`credentials/store.py`, ignored by `main`).
NOT_JUDGED = {"request_count", "row_version"}
STATUS = ("last_status", "last_status_at", "last_error_code", "last_error_reason", "last_error_message",
          "last_error_reset_at")


def recovered_state(document: Any) -> Any:
    """`auth.json` as the run leaves it, the pools both programs load when a conversation starts included
    (a missing file reads as empty)."""
    document = json.loads(json.dumps(document or {}))
    for key, empty in (("credential_pool", {}), ("providers", {})):
        if document.get(key) == empty:
            del document[key]
    document.pop("version", None)
    return document


def same_auth(main: Any, ours: Any, path: str = "", benched_at: float | None = None) -> list[str]:
    """Where the two `auth.json` documents differ, modulo clock readings (see CLOCK_KEYS)."""
    if isinstance(main, dict) and isinstance(ours, dict):
        at = main.get("last_status_at") if isinstance(main.get("last_status_at"), int | float) else benched_at
        ours_at = ours.get("last_status_at") if isinstance(ours.get("last_status_at"), int | float) else benched_at
        out = []
        for key in sorted(set(main) | set(ours)):
            if key in CLOCK_KEYS or key in NOT_JUDGED \
                    or (key == "id" and key in main and key in ours):
                continue
            left, right = main.get(key), ours.get(key)
            if key in BENCH_KEYS and isinstance(left, int | float) and isinstance(right, int | float) \
                    and at is not None and ours_at is not None:
                if abs((left - at) - (right - ours_at)) > 5:
                    out.append(f"{path}.{key}: main benches {left - at:.0f}s, ours {right - ours_at:.0f}s")
                continue
            out += same_auth(left, right, f"{path}.{key}", at)
        return out
    if isinstance(main, list) and isinstance(ours, list) and len(main) == len(ours):
        return [d for i, (m, o) in enumerate(zip(main, ours, strict=True)) for d in same_auth(m, o, f"{path}[{i}]")]
    return [] if main == ours else [f"{path}: main {main!r}, ours {ours!r}"]


def check(main: dict[str, Any], ours: dict[str, Any]) -> None:
    assert ours["sent"] == main["sent"]
    assert ours["tokens"] == main["tokens"]
    assert same_outputs(ours["outputs"], main["outputs"]), (ours["outputs"], main["outputs"])
    assert same_waits(main["gaps"], ours["gaps"]), {"main": main["gaps"], "ours": ours["gaps"]}
    differences = same_auth(recovered_state(main["auth"]), recovered_state(ours["auth"]))
    assert differences == [], "\n".join(differences)


def same_outputs(ours: list[Any], main: list[Any]) -> bool:
    """Each run's exit code and words; a reset time each side read from its own clock may be a minute apart."""
    return len(ours) == len(main) and all(
        a[0] == b[0] and (a[1] == b[1] or same_but_clock(a[1], b[1])) for a, b in zip(ours, main, strict=True))


def case(entry: Scenario) -> Case:
    if isinstance(entry, tuple):
        return Case(*entry)
    return entry if isinstance(entry, Case) else entry()


ANTHROPIC = "model:\n  provider: anthropic\n  default: claude-sonnet-4-6\n"
ANTHROPIC_LIMITED = {"status": 429, "body": {"type": "error", "error": {
    "type": "rate_limit_error", "message": "This request would exceed the rate limit for your organization of 30,000 "
                                           "input tokens per minute."}},
    "clock": {"anthropic-ratelimit-tokens-reset": ["iso", 3600]}}
RETIRED = {"status": 404, "body": {"error": {
    "message": "This model is no longer free. To continue using the paid variant, switch to 'deepseek-v4-pro'.",
    "code": 404}}}
DEPRECATED = {"status": 404, "body": {"error": {"message": "The model `deepseek-chat` has been deprecated and is no "
                                                          "longer available.", "type": "invalid_request_error"}}}
SCENARIOS.update({
    # 1. An OAuth login refused mid-conversation.
    "Codex 401 token expired, the refresh succeeds: refreshed once, resent": Case(
        CODEX, CODEX_ENV, [CODEX_EXPIRED, OK], CODEX_AUTH, [CODEX_RENEWED]),
    "Codex 401 token expired, the refresh is refused: sign in again": Case(
        CODEX, CODEX_ENV, [CODEX_EXPIRED], CODEX_AUTH, [GRANT_GONE]),
    "Nous 401, the refresh succeeds: refreshed once, resent": lambda: nous_case(
        [NOUS_EXPIRED, OK], renew=True),
    "Nous 401, the refresh is refused: sign in again": lambda: nous_case(
        [NOUS_EXPIRED], renew=False),
    # 2. A quota error that names its reset.
    "Codex usage_limit_reached with resets_in_seconds on the only login": Case(
        CODEX, CODEX_ENV, [CODEX_SPENT, OK], CODEX_AUTH),
    "429 with X-RateLimit-Reset an hour out, two keys: the second key, the first benched": (
        PRIMARY, TWO_KEYS, [RESET_HOUR, OK]),
    "429 with X-RateLimit-Reset an hour out on the only key": (PRIMARY + NO_CYCLES, ONE_KEY, [RESET_HOUR, OK]),
    "429 with anthropic-ratelimit-tokens-reset 20 s out on the only key": (
        PRIMARY, ONE_KEY, [{**LIMITED, "clock": {"anthropic-ratelimit-tokens-reset": ["iso", 20]}}, OK]),
    "429 with anthropic-ratelimit-tokens-reset an hour out, two keys": (
        PRIMARY, TWO_KEYS, [{**LIMITED, "clock": {"anthropic-ratelimit-tokens-reset": ["iso", 3600]}}, OK]),
    "402 naming a window, two keys: the second key, the first benched until then": (PRIMARY, TWO_KEYS, [
        {"status": 402, "body": {"error": {"message": "Usage limit reached for this window. Resets in 4 hours."}}},
        OK]),
    "402 naming a window on the only key": (PRIMARY, ONE_KEY, [
        {"status": 402, "body": {"error": {"message": "Usage limit reached for this window. Resets in 4 hours."}}}]),
    # 3. A model the provider retired.
    "404 a retired free route: the words at once": (PRIMARY, ONE_KEY, [RETIRED]),
    "404 a retired free route with a fallback: switch at once": (PRIMARY + FALLBACK, ONE_KEY, [RETIRED, OK]),
    "404 a deprecated model: the words at once (intended)": Case(
        PRIMARY + NO_CYCLES, ONE_KEY, [DEPRECATED],
        intended=(3, 1, "Model 'deepseek-flash' isn't available on DeepSeek. Pick a different model")),
    # 4. Rate limits and the provider's wait.
    "429 with Retry-After as an HTTP date: wait until then": (
        PRIMARY, ONE_KEY, [{**LIMITED, "clock": {"Retry-After": ["http_date", 5]}}, OK]),
    "429 with retry-after-ms only: main reads no such header": (
        PRIMARY, ONE_KEY, [{**LIMITED, "headers": {"retry-after-ms": "4000"}}, OK]),
    # 5. Rotation across three keys, and the next conversation.
    "three keys: a reset bench, a refused key, the third; the next run starts from the third": Case(
        PRIMARY, THREE_KEYS, [RESET_HOUR, REFUSED, OK], runs=2),
    "Anthropic 429 with anthropic-ratelimit-tokens-reset, two keys: the model benched on the first, the second key":
        Case(ANTHROPIC, "ANTHROPIC_API_KEY=sk-ant-api03-one\nANTHROPIC_API_KEY_2=sk-ant-api03-two\n"
                        "ANTHROPIC_BASE_URL=$ORIGIN\n", [ANTHROPIC_LIMITED, OK]),
    "Codex usage_limit_reached every time on the only login: the words name the reset": Case(
        CODEX + NO_CYCLES, CODEX_ENV, [CODEX_SPENT], CODEX_AUTH),
    # 6. xAI OAuth at its Grok Build proxy (the shim moves the real host here): the client headers it requires.
    "xAI OAuth through cli-chat-proxy.grok.com: the Grok Build client headers": Case(XAI, "", [OK], XAI_AUTH),
    "xAI OAuth with the client version the user configured": Case(
        XAI + "  default_headers:\n    x-grok-client-version: 9.9.9\n", "", [OK], XAI_AUTH),
})


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_recovery_sends_what_main_sends(tmp_path: Path, name: str) -> None:
    scenario = case(SCENARIOS[name])
    main, ours = run("main", tmp_path, scenario), run("ours", tmp_path, scenario)
    if scenario.intended is None:
        check(main, ours)
        return
    main_sent, ours_sent, words = scenario.intended
    assert (len(main["sent"]), len(ours["sent"])) == (main_sent, ours_sent)
    assert ours["stdout"].startswith(words) and ours["exit"] == main["exit"]


if os.environ.get("HERMES_RECOVERY_DEBUG"):  # both sides of one scenario, printed, while developing

    def test_debug(tmp_path: Path) -> None:
        scenario = case(SCENARIOS[os.environ["HERMES_RECOVERY_DEBUG"]])
        for side in os.environ.get("HERMES_RECOVERY_SIDES", "main,ours").split(","):
            print(side, json.dumps(run(side, tmp_path, scenario), indent=1, ensure_ascii=False))
