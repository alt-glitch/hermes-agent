"""Replay the gateway_delivery counterexamples on the real baseline code (770108ef16).

Run inside the baseline environment (b.sh puts the baseline tree on PYTHONPATH and points
HERMES_HOME at BENCH_HOME). Each case runs in its own child process with fresh HERMES_HOME /
HERMES_RUNTIME_DIR directories under BENCH_HOME, one step per TLA+ action of the shortest path in
chart-old/<Spec>Old/report.md.

    replay_old.py                    # every case
    replay_old.py inbound lock       # named cases: inbound, outbound, lock

Patched, and why (true externals only):
  * inbound: the WhatsApp Cloud transport. The adapter's `httpx.AsyncClient` is a recording Graph
    API that answers 200; `bind_listener` binds no socket. Adapters connect, fail, disconnect and
    reconnect through the real runner code. The webhook body goes to the real `_dispatch_payload`
    (what `_handle_webhook` calls after the HMAC check). `GatewayRunner._run_agent` (the model provider) returns a canned final and holds
    the first turn open until the redelivery has arrived, like a slow model call.
  * outbound: the platform's send/edit API. A recording chat applies each write and answers it
    with the trace's outcome (acked, timed out after it landed, refused).
  * lock: nothing is patched in the lock code. Two real child processes call the real
    `gateway.status.acquire_scoped_lock`; each holds at the line between `os.open(O_CREAT|O_EXCL)`
    and `json.dump` (a wrapper on `json.dump` that waits for the parent's go before dumping), so
    the parent can run the trace's interleaving. `_read_json_file` and `_unlink_quietly` are
    wrapped only to print what they saw.
The last line is REPRODUCED: <invariants> (exit 0) or NOT REPRODUCED: <invariants> (exit 1).
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = Path(os.environ["HERMES_HOME"])  # BENCH_HOME, via b.sh

CASES = {  # case -> (invariant, old spec)
    "inbound": ("MessageIdActsOnce", "InboundDedupeOld"),
    "outbound": ("FinalShownExactlyOnce", "OutboundWriteOld"),
    "lock": ("OneHolderPerToken", "TokenLockOld"),
}


def say(text: str) -> None:
    print(text, flush=True)


# ── inbound: InboundDedupeOld ─────────────────────────────────────────────────────────────────

WAMID = "wamid.X"


def _webhook_body(text: str) -> dict:
    message = {"id": WAMID, "from": "15550001", "timestamp": str(int(time.time())), "type": "text",
               "text": {"body": text}}
    value = {"metadata": {"phone_number_id": "1"}, "contacts": [{"wa_id": "15550001", "profile": {"name": "U"}}],
             "messages": [message]}
    return {"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{"field": "messages", "value": value}]}]}


async def _until(predicate, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


class GraphAPI:
    """The Meta Graph API behind every adapter's httpx client: records each POST, answers 200."""

    def __init__(self):
        self.posts: list[tuple[str, dict]] = []

    def client(self, name_of):
        graph = self

        class Response:
            status_code = 200

            def __init__(self, n):
                self.n = n

            def json(self):
                return {"messages": [{"id": f"wamid.out{self.n}"}]}

        class Client:
            def __init__(self, *a, **k):
                self.owner = None

            async def post(self, url, headers=None, json=None):
                graph.posts.append((name_of(self), json or {}))
                return Response(len(graph.posts))

            async def aclose(self):
                return None
        return Client

    def texts(self, body):
        return [owner for owner, payload in self.posts if payload.get("type") == "text"
                and payload.get("text", {}).get("body") == body]


async def case_inbound() -> bool:
    home = Path(os.environ["HERMES_HOME"])
    # Queue mode keeps the busy path independent of whether an agent object is registered: the
    # default `interrupt` reaches the same admission while the turn is still being set up.
    (home / "config.yaml").write_text("display:\n  busy_input_mode: queue\n")
    os.environ["WHATSAPP_CLOUD_ALLOW_ALL_USERS"] = "true"
    os.environ["GATEWAY_ALLOW_ALL_USERS"] = "true"
    import gateway.platforms.shared_ingress as shared_ingress
    import plugins.platforms.whatsapp_cloud.adapter as wa
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.run import GatewayRunner
    from gateway.session_authority import initialize_session_authority
    from gateway.session_ingress_context import register_transport_home
    from hermes_constants import get_hermes_home

    adapters: list = []  # A1, then the reconnect's A2

    def name_of(client):
        return next((f"A{i + 1}" for i, a in enumerate(adapters) if a._http_client is client), "a closed client")

    graph = GraphAPI()
    wa.httpx.AsyncClient = graph.client(name_of)

    async def no_bind(adapter, app, host, port, path, **kw):  # the webhook server's socket
        return None
    shared_ingress.bind_listener = no_bind
    platform = Platform.WHATSAPP_CLOUD
    pcfg = PlatformConfig(enabled=True, token="t", extra={
        "phone_number_id": "1", "access_token": "x", "app_secret": "s", "verify_token": "v"})
    config = GatewayConfig(multiplex_profiles=False, sessions_dir=home / "sessions")
    config.platforms[platform] = pcfg
    runner = GatewayRunner(config)
    calls: list[str] = []
    model_answers = asyncio.Event()

    async def run_agent(**kwargs):  # the model provider: answers once the redelivery is in
        calls.append(kwargs.get("message"))
        await model_answers.wait()
        return {"final_response": "the answer to X", "messages": [], "tools": [], "history_offset": 0,
                "last_prompt_tokens": 0}

    runner._run_agent = run_agent
    from hermes_cli.plugins import discover_plugins
    discover_plugins()  # as GatewayRunner.start does (run_startup.py:1083), registers the platform plugins
    a1 = await runner._create_adapter_off_loop_deps(platform, pcfg)
    adapters.append(a1)
    await a1.connect()
    runner.adapters = {platform: a1}
    register_transport_home(runner, None, home)
    await initialize_session_authority(runner, profile_id=str(get_hermes_home()), instance_id="replay")
    runner._wire_adapter_handlers(a1)
    db = sqlite3.connect(home / "state.db")

    def rows():
        return db.execute("SELECT request_id, status FROM session_admissions ORDER BY seq").fetchall()

    def answers():
        return graph.texts("the answer to X")

    say(f"  busy_input_mode={runner._busy_input_mode!r}, adapter cache type: {type(a1._seen_wamids).__name__}")
    body = _webhook_body("hello")
    try:
        await a1._dispatch_payload(body)
        await _until(lambda: bool(rows()))
        say(f"  1. X arrives and is admitted: A1._dedup_wamid records {WAMID} (A1 cache={list(a1._seen_wamids)}); "
            f"admit_message commits the row {rows()}")
        await _until(lambda: bool(calls))
        say(f"  2. the turn starts: the drain claims the row {rows()}; _run_agent called {len(calls)}x, "
            "the model has not answered yet")

        a1._set_fatal_error("webhook_lost", "replay: the webhook transport failed", retryable=True)
        await runner._handle_adapter_fatal_error(a1)
        await runner._reconnect_failed_platform(platform, time.monotonic() + 1)
        a2 = runner.adapters[platform]
        adapters.append(a2)
        say(f"  3. the reconnect watcher installs a new adapter: A1's fatal error queued it and disconnected A1 "
            f"(A1 http client={a1._http_client}); _reconnect_failed_platform built and connected "
            f"{type(a2).__name__} A2 (installed={a2 is not a1}); carry_inbound_dedup(A1, A2) left "
            f"A2 cache={list(a2._seen_wamids)} (it copies only MessageDeduplicator attributes)")

        await a2._dispatch_payload(body)
        await asyncio.sleep(0.5)
        pending = [t for t in a2._background_tasks | set(a2._session_tasks.values()) if not t.done()]
        say(f"  4. the platform redelivers {WAMID}: A2._dedup_wamid admits it (A2 cache={list(a2._seen_wamids)}); "
            f"admit_message resolves it to the same row {rows()} and A2's handler waits on it "
            f"({len(pending)} pending A2 task); _run_agent still called {len(calls)}x")

        model_answers.set()
        await _until(lambda: len(answers()) >= 2, 8.0)
        await asyncio.sleep(1.0)
        say(f"  5. the turn ends and its reply is sent: row {rows()}; _run_agent called {len(calls)}x; "
            f"Graph API received 'the answer to X' {len(answers())}x (through {answers()})")
    finally:
        runner.session_store.close_all_db_handles()
    return len(calls) > 1 or len(answers()) > 1


# ── outbound: OutboundWriteOld ────────────────────────────────────────────────────────────────

async def case_outbound() -> bool:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from gateway.platforms.base_chunking import chunk_markdown_message
    from gateway.stream_consumer import GatewayStreamConsumer, StreamConsumerConfig

    deltas = ["alpha ", "beta "]
    final = "".join(deltas)
    trace = [  # (TLA+ action, call the consumer must make, outcome the platform gives)
        ("PreviewSendLands", "send", "acked"),
        ("FinalEditTimesOutButLands", "edit_message", "timed out after it landed"),
        ("StripEditDoesNotLand", "edit_message", "refused"),
        ("TailSendLands", "send", "acked"),
    ]
    chat: dict[str, str] = {}
    order: list[str] = []
    seen: list[str] = []
    step = iter(range(len(trace)))

    def outcome(call: str, detail: str) -> str:
        i = next(step, None)
        if i is None:
            say(f"     extra {call} {detail}: not in the trace")
            seen.append(call)
            return "acked"
        action, want, result = trace[i]
        seen.append(call)
        say(f"  {i + 1}. {action}: consumer calls adapter.{call}{detail} -> {result}"
            + ("" if call == want else f"  (trace expected {want})"))
        return result

    def ok(mid):
        return SimpleNamespace(success=True, message_id=mid, error=None, retryable=False, raw_response=None)

    def failed(error):
        return SimpleNamespace(success=False, message_id=None, error=error, retryable=False, raw_response=None)

    async def send(chat_id=None, content="", reply_to=None, metadata=None, **kw):
        result = outcome("send", f"({content!r})")
        if result == "refused":
            return failed("Bad Request")
        mid = f"m{len(order) + 1}"
        chat[mid] = content
        order.append(mid)
        return ok(mid) if result == "acked" else failed("Timed out")

    async def edit(chat_id=None, message_id=None, content="", **kw):
        result = outcome("edit_message", f"({message_id}, {content!r}, finalize={kw.get('finalize')})")
        if result == "refused":
            return failed("Bad Request: message can't be edited")
        chat[message_id] = content
        return ok(message_id) if result == "acked" else failed("Timed out")

    adapter = MagicMock(spec=["send", "edit_message", "delete_message", "MAX_MESSAGE_LENGTH",
                              "REQUIRES_EDIT_FINALIZE", "truncate_message"])
    adapter.REQUIRES_EDIT_FINALIZE = False
    adapter.MAX_MESSAGE_LENGTH = 4096
    adapter.send = AsyncMock(side_effect=send)
    adapter.edit_message = AsyncMock(side_effect=edit)
    adapter.delete_message = AsyncMock(return_value=True)
    adapter.truncate_message = lambda content, max_length=4096, len_fn=None: chunk_markdown_message(content, max_length, len_fn)

    consumer = GatewayStreamConsumer(adapter, "chat", StreamConsumerConfig(edit_interval=0.0, buffer_threshold=8, cursor=""))
    task = asyncio.create_task(consumer.run())
    for delta in deltas:
        consumer.on_delta(delta)
        await asyncio.sleep(0.001)
    consumer.finish()
    await asyncio.wait_for(task, timeout=20)
    shown = [chat[m] for m in order]
    say(f"     chat shows {shown}; final {final!r}; final_content_delivered={consumer.final_content_delivered}, "
        f"delivery_uncertain={consumer.delivery_uncertain}")
    visible = "".join(shown)
    duplicated = [d.strip() for d in deltas if visible.count(d.strip()) > 1]
    missing = [d.strip() for d in deltas if d.strip() not in visible]
    say(f"     shown more than once: {duplicated}; missing: {missing}")
    matches_trace = seen == [want for _, want, _ in trace]
    return matches_trace and consumer.final_content_delivered and bool(duplicated or missing)


# ── lock: TokenLockOld ────────────────────────────────────────────────────────────────────────

TOKEN = "123456:replay-bot-token"
SCOPE = "telegram-bot-token"


def racer(name: str, sync: Path) -> None:
    """One gateway process acquiring the token lock; prints JSON lines for the parent."""
    import gateway.status as status
    real_dump, real_read, real_unlink = json.dump, status._read_json_file, status._unlink_quietly

    def emit(**fields):
        print(json.dumps({"racer": name, **fields}), flush=True)

    def read(path, **kw):
        record = real_read(path, **kw)
        if str(path).endswith(".lock"):
            emit(event="read", exists=path.exists(), record=record and {"pid": record.get("pid")})
        return record

    def unlink(path):
        if str(path).endswith(".lock"):
            emit(event="unlink", inode=path.stat().st_ino if path.exists() else None)
        real_unlink(path)

    def dump(obj, handle, *args, **kw):
        if isinstance(obj, dict) and "identity_hash" in obj:
            emit(event="created", inode=os.fstat(handle.fileno()).st_ino)
            go = sync / f"go-{name}"
            while not go.exists():
                time.sleep(0.01)
            real_dump(obj, handle, *args, **kw)
            handle.flush()
            emit(event="dumped", inode=os.fstat(handle.fileno()).st_ino, links=os.fstat(handle.fileno()).st_nlink)
            return
        real_dump(obj, handle, *args, **kw)

    status._read_json_file, status._unlink_quietly, json.dump = read, unlink, dump
    acquired, existing = status.acquire_scoped_lock(SCOPE, TOKEN)
    emit(event="returned", acquired=acquired, pid=os.getpid())


class Racer:
    def __init__(self, name: str, sync: Path):
        self.name = name
        self.proc = subprocess.Popen([sys.executable, str(HERE), "--racer", name, str(sync)],
                                     stdout=subprocess.PIPE, text=True, env=dict(os.environ))

    def until(self, event: str) -> list[dict]:
        seen = []
        for line in self.proc.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            msg = json.loads(line)
            seen.append(msg)
            if msg["event"] == event:
                return seen
        raise RuntimeError(f"{self.name} exited before {event}")


def case_lock() -> bool:
    lock_dir = Path(os.environ["HERMES_GATEWAY_LOCK_DIR"])
    sync = Path(os.environ["HERMES_HOME"]) / "sync"
    sync.mkdir(parents=True, exist_ok=True)
    lock_dir.mkdir(parents=True, exist_ok=True)
    import gateway.status as status
    lock = status._get_scope_lock_path(SCOPE, TOKEN)

    def on_disk():
        if not lock.exists():
            return "no lock file"
        raw = lock.read_text()
        return f"inode {lock.stat().st_ino}, " + (f"record pid {json.loads(raw)['pid']}" if raw.strip() else "empty")

    p1 = Racer("P1", sync)
    m = p1.until("created")
    say(f"  1. P1 finds no lock file: _read_json_file -> {m[0]['record']} (exists={m[0]['exists']})")
    say(f"  2. P1 creates the lock file (O_EXCL): os.open made inode {m[-1]['inode']}, P1 is about to json.dump; "
        f"on disk: {on_disk()}")
    p2 = Racer("P2", sync)
    m = p2.until("created")
    reads = [x for x in m if x["event"] == "read"]
    unlinks = [x for x in m if x["event"] == "unlink"]
    say(f"  3. P2 reads an empty lock file: _read_json_file -> {reads[0]['record']} (exists={reads[0]['exists']})")
    say(f"  4. P2 unlinks the lock file: _unlink_quietly removed inode {unlinks[0]['inode'] if unlinks else '?'} "
        "(\"previous process died between O_EXCL create and json.dump()\")")
    say(f"  5. P2 creates the lock file (O_EXCL): os.open made inode {m[-1]['inode']}; on disk: {on_disk()}")
    (sync / "go-P1").touch()
    d1 = p1.until("returned")
    dumped = [x for x in d1 if x["event"] == "dumped"][0]
    say(f"  6. P1 writes its record: json.dump into inode {dumped['inode']} (links={dumped['links']}); "
        f"acquire_scoped_lock returned {d1[-1]['acquired']} in pid {d1[-1]['pid']}")
    (sync / "go-P2").touch()
    d2 = p2.until("returned")
    say(f"  7. P2 writes its record: acquire_scoped_lock returned {d2[-1]['acquired']} in pid {d2[-1]['pid']}; "
        f"on disk: {on_disk()}")
    p1.proc.wait(10)
    p2.proc.wait(10)
    both = d1[-1]["acquired"] is True and d2[-1]["acquired"] is True
    say(f"     both processes hold the {SCOPE} lock for one token: {both}")
    return both


# ── driver ────────────────────────────────────────────────────────────────────────────────────

def child(case: str) -> None:
    runner = {"inbound": lambda: asyncio.run(case_inbound()), "outbound": lambda: asyncio.run(case_outbound()),
              "lock": case_lock}[case]
    print(f"RESULT {case} {'reproduced' if runner() else 'not'}", flush=True)


def main(names: list[str]) -> int:
    reproduced, missed = [], []
    for case in names or list(CASES):
        invariant, spec = CASES[case]
        base = ROOT / f"{case}-{os.getpid()}"
        env = dict(os.environ, HERMES_HOME=str(base / "home"), HERMES_RUNTIME_DIR=str(base / "rt"),
                   HERMES_GATEWAY_LOCK_DIR=str(base / "locks"))
        (base / "home").mkdir(parents=True, exist_ok=True)
        say(f"{invariant} ({spec}, case {case}):")
        out = subprocess.run([sys.executable, str(HERE), "--case", case], env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300).stdout
        result = None
        for line in out.splitlines():
            if line.startswith("RESULT "):
                result = line.split()[2]
            else:
                say(line)
        (reproduced if result == "reproduced" else missed).append(invariant)
    for invariant in reproduced:
        say(f"REPRODUCED: {invariant}")
    if missed:
        say(f"NOT REPRODUCED: {' '.join(missed)}")
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--case"]:
        child(sys.argv[2])
    elif sys.argv[1:2] == ["--racer"]:
        racer(sys.argv[2], Path(sys.argv[3]))
    else:
        sys.exit(main(sys.argv[1:]))
