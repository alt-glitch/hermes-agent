"""Recovery inside the client: the same failure sequence at a local stand-in, through `main` and
through this tree (`hermes -z`), must make each side send the same requests in the same order
(which key, which model, streamed or not, how long it waited first) and leave the user with the
same words and exit code.

The stand-in (`tests/e2e/failing_provider.py`) answers each agent request with the next step of a
scenario. The primary is DeepSeek pointed at the stand-in through `DEEPSEEK_BASE_URL` (its keys may
go there, as `main` allows); the fallback, where one is configured, is a custom endpoint on the
same stand-in. Waits are compared loosely: both sides draw their backoff with jitter, so a wait
matches when both are immediate or both fall within 60%..165% of each other.

Not covered here: OAuth refresh on 401 (main's token endpoints are fixed URLs; the integration
test `test_model_recovery.py` drives the rewrite's refresh against a stand-in token endpoint), and
the recovery cycles past the first (main waits 15/30/60/60/60 s; one cycle is compared).
"""
from __future__ import annotations

import itertools
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from main_tree import hermes, launcher, requires_main
from tests.e2e import failing_provider

pytestmark = requires_main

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

SCENARIOS: dict[str, tuple[str, str, list[dict[str, Any]]]] = {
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


def run(side: str, root: Path, config: str, env: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = failing_provider.serve(steps, log)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    (home / "config.yaml").write_text(config.replace("$URL", url))
    (home / ".env").write_text(env.replace("$URL", url))
    environ = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), HOME=str(root / side),
                   TZ="UTC", NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    argv = [str(launcher()), str(hermes())] if side == "main" else [str(Path(sys.executable).parent / "hermes")]
    try:
        proc = subprocess.run([*argv, "-z", "hi"], env=environ, cwd=work, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=600)
    finally:
        server.shutdown()
        server.server_close()
        _stop_gateways(home)
    sent = [r for r in failing_provider.requests(log) if r["method"] == "POST" and r["turn"]]
    gaps = [later["at"] - earlier["at"] for earlier, later in itertools.pairwise(sent)]
    return {"exit": proc.returncode, "stdout": proc.stdout.strip(), "gaps": gaps,
            "sent": [(r["key"], r["model"], r["stream"], r["stream_options"], r["status"]) for r in sent]}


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


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_recovery_sends_what_main_sends(tmp_path: Path, name: str) -> None:
    config, env, steps = SCENARIOS[name]
    main = run("main", tmp_path, config, env, steps)
    ours = run("ours", tmp_path, config, env, steps)
    assert ours["sent"] == main["sent"]
    assert ours["stdout"] == main["stdout"]
    assert ours["exit"] == main["exit"]
    assert all(same_wait(m, o) for m, o in zip(main["gaps"], ours["gaps"], strict=True)), (main["gaps"], ours["gaps"])
