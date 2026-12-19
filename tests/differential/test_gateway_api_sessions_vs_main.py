"""The `/api/sessions` routes against `main`'s API server, request for request.

Each side runs its real gateway (`hermes gateway run` with `API_SERVER_KEY` set) on its own copy of one seed home,
with its own `tests/e2e/fake_provider.py` playing the same script. `SEQUENCE` goes to both in order; a later step
may name an id an earlier answer returned (`Exchange.of`). Each answer is compared after `normalize`: status, the
headers a client reads (`HEADERS`), and the JSON body (or, for a stream, its named events) with generated ids and
instants replaced by stable placeholders (the n-th distinct id seen is `<id:n>` on both sides, so "the fork names
its parent" is still checked). `main`'s answers are kept under `CAPTURES` for reading.

Skipped unless `HERMES_MAIN` names `main`'s checkout. Differences that are intended are folded out of both sides
before the comparison (`fold`), each with the `contracts/intended/REASONS.md` row that explains it.
"""

import contextlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil
import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("posix")]

KEY = "diff-key-0123456789abcdef"
CAPTURES = Path(os.environ.get("HERMES_API_CAPTURES") or Path(
    os.environ.get("HERMES_MAIN") or "/home/dev/workspaces/_refs/hermes-baseline").parent / "tmp/gateway-api/captures")
HEADERS = ("content-type", "x-hermes-session-id", "x-hermes-session-key", "retry-after")
SCRIPT: list[dict[str, Any]] = [
    {"text": "Hi there.", "cached": 4},   # the cache's part is still prompt to the API (main: session_prompt_tokens)
    {"text": "Streaming reply."},
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
    {"text": "It printed hi.", "cached": 3, "cache_write": 2},
    {"text": "Created reply."},
    {"text": "Bonjour à vous."},
]


@dataclass
class Exchange:
    name: str
    status: int
    headers: dict[str, str]
    body: Any                                    # parsed JSON, a list of (event, data) for a stream, or text


@dataclass(frozen=True)
class Step:
    name: str
    method: str
    path: str | Callable[[dict[str, Exchange]], str]
    body: Any = None                             # JSON value; bytes are sent as they are
    auth: bool = True
    headers: tuple[tuple[str, str], ...] = ()


def _first_message(seen: dict[str, Exchange], kind: str = "assistant") -> int:
    rows = seen["messages"].body["data"]
    return next(row["id"] for row in rows if row["role"] == kind)


SEQUENCE: tuple[Step, ...] = (
    Step("auth_missing", "GET", "/api/sessions", auth=False),
    Step("list_empty", "GET", "/api/sessions"),
    Step("create", "POST", "/api/sessions", {"id": "s1", "title": "First"}),
    Step("create_again", "POST", "/api/sessions", {"id": "s1"}),
    Step("create_generated", "POST", "/api/sessions", {"source": "browser", "system_prompt": "Be brief."}),
    Step("create_bad_id", "POST", "/api/sessions", {"id": "bad\nid"}),
    Step("create_bad_prompt", "POST", "/api/sessions", {"id": "s9", "system_prompt": 5}),
    Step("create_not_json", "POST", "/api/sessions", b"{nope"),
    Step("create_not_object", "POST", "/api/sessions", [1, 2]),
    Step("get", "GET", "/api/sessions/s1"),
    Step("get_missing", "GET", "/api/sessions/nope"),
    Step("patch", "PATCH", "/api/sessions/s1", {"title": "Renamed", "pinned": True}),
    Step("patch_unknown", "PATCH", "/api/sessions/s1", {"color": "red", "model": "x"}),
    Step("patch_not_bool", "PATCH", "/api/sessions/s1", {"archived": "yes"}),
    Step("patch_missing", "PATCH", "/api/sessions/nope", {"title": "x"}),
    Step("chat", "POST", "/api/sessions/s1/chat", {"message": "Hello"}),
    Step("chat_missing_message", "POST", "/api/sessions/s1/chat", {"message": "  "}),
    Step("chat_missing_session", "POST", "/api/sessions/nope/chat", {"message": "Hello"}),
    Step("chat_stream", "POST", "/api/sessions/s1/chat/stream", {"input": "Stream please"}),
    Step("chat_stream_tool", "POST", "/api/sessions/s1/chat/stream", {"message": "Run echo hi"}),
    Step("messages", "GET", "/api/sessions/s1/messages"),
    Step("messages_oldest", "GET", "/api/sessions/s1/messages?order=oldest&limit=2"),
    Step("messages_offset", "GET", "/api/sessions/s1/messages?order=oldest&limit=1&offset=1"),
    Step("messages_latest", "GET", "/api/sessions/s1/messages?limit=2"),
    Step("messages_bad_order", "GET", "/api/sessions/s1/messages?order=sideways"),
    Step("messages_bad_limit", "GET", "/api/sessions/s1/messages?limit=-1"),
    Step("messages_bad_preview", "GET", "/api/sessions/s1/messages?tool_preview_chars=0"),
    Step("messages_preview", "GET", "/api/sessions/s1/messages?tool_preview_chars=4"),
    Step("messages_missing", "GET", "/api/sessions/nope/messages"),
    Step("message_one", "GET", lambda seen: f"/api/sessions/s1/messages/{_first_message(seen)}"),
    Step("message_not_int", "GET", "/api/sessions/s1/messages/abc"),
    Step("message_absent", "GET", "/api/sessions/s1/messages/999999"),
    Step("get_after_chat", "GET", "/api/sessions/s1"),
    Step("fork", "POST", "/api/sessions/s1/fork", {"id": "s1-fork"}),
    Step("fork_again", "POST", "/api/sessions/s1/fork", {"id": "s1-fork"}),
    Step("fork_titled", "POST", "/api/sessions/s1-fork/fork", {"title": "Side path"}),
    Step("fork_missing", "POST", "/api/sessions/nope/fork", {}),
    Step("source_after_fork", "GET", "/api/sessions/s1"),
    Step("fork_messages", "GET", "/api/sessions/s1-fork/messages?order=oldest"),
    Step("list", "GET", "/api/sessions"),
    Step("list_limited", "GET", "/api/sessions?limit=1"),
    Step("list_by_title", "GET", "/api/sessions?title=Renamed"),
    Step("list_by_source", "GET", "/api/sessions?source=hermes_browser"),
    Step("model_lock", "POST", "/api/sessions/s1/model", {"model": "fake-model", "provider": "custom"}),
    Step("model_lock_nothing", "POST", "/api/sessions/s1/model", {}),
    Step("model_lock_missing", "POST", "/api/sessions/nope/model", {"model": "fake-model"}),
    Step("get_locked", "GET", "/api/sessions/s1"),
    Step("chat_generated", "POST", lambda seen: f"/api/sessions/{seen['create_generated'].body['session']['id']}/chat",
         {"message": "First words"}),
    Step("create_prompted", "POST", "/api/sessions", {"id": "s2", "system_prompt": "Be brief."}),
    Step("chat_prompted", "POST", "/api/sessions/s2/chat", {"message": "Bonjour", "instructions": "Answer in French."}),
    Step("get_prompted", "GET", "/api/sessions/s2"),
    Step("patch_more", "PATCH", "/api/sessions/s2", {"hidden": True, "unread": True, "end_reason": "user_closed",
                                                   "title": None}),
    Step("list_hidden", "GET", "/api/sessions?title=Renamed&include_hidden=true"),
    Step("list_children", "GET", "/api/sessions?include_children=1&limit=2&offset=1"),
    Step("archive", "PATCH", "/api/sessions/s1-fork", {"archived": True}),
    Step("list_after_archive", "GET", "/api/sessions"),
    Step("delete", "DELETE", "/api/sessions/s1-fork"),
    Step("delete_again", "DELETE", "/api/sessions/s1-fork"),
    Step("get_deleted", "GET", "/api/sessions/s1-fork"),
    Step("list_final", "GET", "/api/sessions"),
)



# --- running one side ------------------------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _seed(home: Path, provider_port: int, api_port: int) -> None:
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{provider_port}/v1\n"
        "  api_key: sk-fake\n")
    (home / ".env").write_text(f"API_SERVER_KEY={KEY}\nAPI_SERVER_PORT={api_port}\nAPI_SERVER_HOST=127.0.0.1\n")


def _command(side: str, home: Path, root: Path) -> tuple[list[str], dict[str, str]]:
    base = {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(root / "locks"), "TZ": "UTC",
            "HOME": str(root), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    if side == "main":
        env = {**environment(), **base}
        env["PATH"] = environment().get("PATH", base["PATH"])
        return [str(hermes()), "gateway", "run"], env
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))} | base
    return [str(Path(sys.executable).parent / "hermes"), "gateway", "run"], env


def _call(port: int, step: Step, path: str) -> Exchange:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    headers = dict(step.headers)
    if step.auth:
        headers["Authorization"] = f"Bearer {KEY}"
    payload: bytes | None = None
    if step.body is not None:
        payload = step.body if isinstance(step.body, bytes) else json.dumps(step.body).encode()
        headers["Content-Type"] = "application/json"
    conn.request(step.method, path, body=payload, headers=headers)
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    got = {k.lower(): v for k, v in response.getheaders()}
    body: Any
    if got.get("content-type", "").startswith("text/event-stream"):
        body = _events(raw.decode())
    else:
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw.decode(errors="replace")
    return Exchange(step.name, response.status, {k: got[k] for k in HEADERS if k in got}, body)


def _events(text: str) -> list[tuple[str | None, Any]]:
    frames: list[tuple[str | None, Any]] = []
    for block in text.split("\n\n"):
        name, data = None, []
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data.append(line[6:])
        if data:
            joined = "\n".join(data)
            try:
                frames.append((name, json.loads(joined)))
            except ValueError:
                frames.append((name, joined))
    return frames


@dataclass
class Run:
    exchanges: dict[str, Exchange] = field(default_factory=dict)
    requests: list[dict[str, Any]] = field(default_factory=list)


def start(side: str, home: Path, root: Path, api_port: int) -> subprocess.Popen[bytes]:
    """*side*'s real gateway on *home*, once its API answers `/health` (its output in `root/gateway.out`)."""
    argv, env = _command(side, home, root)
    with (root / "gateway.out").open("wb") as out:
        proc = subprocess.Popen(argv, env=env, cwd=home, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)
    deadline = time.monotonic() + 120
    while True:
        try:
            if _call(api_port, Step("health", "GET", "/health", auth=False), "/health").status == 200:
                return proc
        except OSError:
            pass
        if proc.poll() is not None or time.monotonic() >= deadline:
            stop(proc)   # reaped here: a gateway that never answered must not outlive the test
            raise AssertionError(f"{side}'s API never answered (its output: {root / 'gateway.out'})")
        time.sleep(0.2)


def stop(proc: subprocess.Popen[bytes]) -> None:
    """Stop a gateway's whole process group, then every process still running on its home: main's gateway starts
    its process-manager worker in a session of its own, which outlives the group under load."""
    try:
        home = psutil.Process(proc.pid).environ().get("HERMES_HOME")
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        home = None
    with contextlib.suppress(ProcessLookupError):   # its whole group already exited
        os.killpg(proc.pid, signal.SIGINT)
    try:
        proc.wait(60)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(10)
    if home is not None:
        _end(_on_home(home))


def _on_home(home: str) -> list[psutil.Process]:
    found = []
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            homed = process.environ().get("HERMES_HOME")
            if process.uids().real == os.getuid() and homed and Path(homed).is_relative_to(home):
                found.append(process)
    return found


def _end(processes: list[psutil.Process]) -> None:
    for process in processes:
        with contextlib.suppress(psutil.NoSuchProcess):
            process.terminate()
    _, alive = psutil.wait_procs(processes, timeout=10)
    for process in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            process.kill()
    psutil.wait_procs(alive, timeout=10)


def _run(side: str, root: Path) -> Run:
    root.mkdir(parents=True, exist_ok=True)
    log = root / "requests.jsonl"
    server = fake_provider.serve([dict(step) for step in SCRIPT], log)
    api_port = _free_port()
    home = root / "home"
    _seed(home, server.server_address[1], api_port)
    proc = start(side, home, root, api_port)
    try:
        run = Run()
        for step in SEQUENCE:
            path = step.path if isinstance(step.path, str) else step.path(run.exchanges)
            run.exchanges[step.name] = _call(api_port, step, path)
        if log.exists():
            run.requests = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        return run
    finally:
        stop(proc)
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Run]:
    assert CHECKOUT is not None
    root = tmp_path_factory.mktemp("api-sessions")
    done = {side: _run(side, root / side) for side in ("main", "rewrite")}
    CAPTURES.mkdir(parents=True, exist_ok=True)
    for side, run in done.items():
        dump = {name: {"status": e.status, "headers": e.headers, "body": e.body} for name, e in run.exchanges.items()}
        (CAPTURES / f"{side}.json").write_text(json.dumps(dump, indent=1, ensure_ascii=False))
        (CAPTURES / f"{side}.model.json").write_text(json.dumps(run.requests, indent=1, ensure_ascii=False))
    shutil.rmtree(root, ignore_errors=True)
    return done


# --- comparing -------------------------------------------------------------------------------------------------

_INSTANTS = frozenset({"started_at", "ended_at", "last_active", "ts", "timestamp", "created", "updated_at"})
_GENERATED = re.compile(r"^(api_\d+_[0-9a-f]{8}|msg_[0-9a-f]{32}|run_[0-9a-f]{32}|call_[0-9A-Za-z_-]+)$")


class Names:
    """Stable placeholders: the n-th distinct generated id (or message row id) is `<id:n>`."""

    def __init__(self) -> None:
        self.seen: dict[str, str] = {}

    def __call__(self, value: object) -> str:
        key = repr(value)
        return self.seen.setdefault(key, f"<id:{len(self.seen) + 1}>")


def normalize(value: Any, names: Names, key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {k: normalize(v, names, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize(v, names, key) for v in value]
    if key in _INSTANTS and isinstance(value, (int, float)) and not isinstance(value, bool):
        return "<time>"
    if key in ("id", "message_id", "next_cursor") and isinstance(value, int) and not isinstance(value, bool):
        return names(value)
    if isinstance(value, str) and _GENERATED.match(value):
        return names(value)
    if key == "next_cursor" and isinstance(value, str):
        return "<cursor>"
    return value


def fold(value: Any, main: bool) -> Any:
    """The intended differences, folded out (REASONS.md, "API server `/api/sessions`" rows):
    - `main` writes a `session_meta` bookkeeping row after the first turn of a gateway session (a
      `messages` row every local reader filters out, counted in `message_count`); the rewrite writes none.
      Every session here with messages holds exactly one, so `main`'s count is one less once it is folded
      (and a page returns what it holds once that row is dropped).
    - `main` stores an API turn's user message as `display_kind: internal_notification` (the row kind of
      self-injected machinery turns); the rewrite stores it as the user's message.
    - What the agent's storage writes for every surface, not this API: `token_count` of a reply, the
      Responses-API bookkeeping keys in `tool_calls` (`call_id`, `response_item_id`), `user_id` `api`, an
      estimated cost of 0.0 for an unpriced model, and a `model_config` (`has_model_config`) after a turn."""
    if isinstance(value, list):
        return [fold(v, main) for v in value if not (isinstance(v, dict) and v.get("role") == "session_meta")]
    if not isinstance(value, dict):
        return value
    out = {k: fold(v, main) for k, v in value.items() if not (main and k in ("call_id", "response_item_id"))}
    if isinstance(value.get("data"), list) and isinstance(out.get("pagination"), dict):
        out["pagination"]["returned"] = len(out["data"])
    if "token_count" in out:
        out["token_count"] = None
    if main and out.get("role") == "user" and out.get("display_kind") == "internal_notification":
        out["display_kind"] = None
    if "message_count" in out:
        if main and out["message_count"]:
            out["message_count"] -= 1
        if out["message_count"]:
            out.pop("has_model_config", None)
        if main and out.get("user_id") == "api":
            out["user_id"] = None
        if main and out.get("estimated_cost_usd") == 0.0:
            out["estimated_cost_usd"] = None
    return out


def _view(exchange: Exchange, names: Names, main: bool) -> dict[str, Any]:
    body = exchange.body
    if isinstance(body, list) and body and isinstance(body[0], tuple):
        body = [[name, data] for name, data in body]
    return {"status": exchange.status, "headers": normalize(exchange.headers, names),
            "body": normalize(fold(body, main), names)}


@pytest.fixture(scope="module")
def views(runs: dict[str, Run]) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for side, run in runs.items():
        names = Names()
        out[side] = {name: _view(exchange, names, side == "main") for name, exchange in run.exchanges.items()}
    return out


@pytest.mark.parametrize("name", [step.name for step in SEQUENCE])
def test_answer_matches_main(name: str, views: dict[str, dict[str, dict[str, Any]]]) -> None:
    main, ours = views["main"][name], views["rewrite"][name]
    assert ours == main


def test_model_sees_the_same_conversation(runs: dict[str, Run]) -> None:
    """The model calls of the turns (those with tools[]) carry the same messages after the system row."""
    def turns(run: Run) -> list[list[tuple[str, str]]]:
        return [[(m["role"], str(m.get("content"))) for m in body["messages"] if m["role"] != "system"]
                for body in run.requests if body.get("tools")]
    assert turns(runs["rewrite"]) == turns(runs["main"])


def test_instructions_reach_the_model(runs: dict[str, Run]) -> None:
    """`instructions` (or `system_message`) on a turn is appended to that turn's system prompt."""
    def last_system(run: Run) -> str:
        bodies = [body for body in run.requests if body.get("tools")]
        return str(bodies[-1]["messages"][0]["content"])
    assert last_system(runs["main"]).endswith("\n\nAnswer in French.")
    assert last_system(runs["rewrite"]).endswith("\n\nAnswer in French.")
