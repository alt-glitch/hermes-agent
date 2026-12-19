"""Build a HERMES_HOME written by `main`'s own gateway, and dump what `main` stored for each chat.

    python tests/differential/main_home.py OUT_DIR

OUT_DIR is rebuilt from scratch: `OUT_DIR/home` is the HERMES_HOME, `OUT_DIR/stored.json` the dump.
Run it with the rewrite's interpreter (the stand-ins need `websockets`, `jwt`, `cryptography`);
`main` runs from its frozen checkout in its own environment (`baseline.env`, as `b.sh` uses it),
with HOME, XDG dirs and the gateway lock dir under OUT_DIR/sandbox.

Every conversation is written by `main`'s real `hermes gateway run` process, its model the scripted
`tests/e2e/fake_provider.py`. How each chat's event reaches it is recorded per chat (`path`):

- `standin`: the adapter is connected to its platform stand-in (`tests/integration/*_standin.py`)
  and the stand-in delivers the event over the platform's own protocol. For Slack the SDK's API
  base URL is pointed at the stand-in by `_SHIM` (slack_sdk has no setting for it); nothing else
  in `main`'s process is changed.
- `handler`: Teams cannot reach a stand-in from `main`'s process (the SDK's token client, MSAL, only
  talks to Microsoft's https authority). `_SHIM` starts a local injector in the process: it builds
  the SDK's `MessageActivity` from a stand-in-shaped activity and awaits `main`'s own
  `TeamsAdapter._on_message`, which hands the event to `main`'s running `GatewayRunner`; the
  adapter's two SDK send calls (`App.send`, `App.reply`) are recorded instead of sent.

Nothing here writes a row: the dump only reads what `main` wrote, and recomputes each stored key with
`main`'s own `build_session_key` from the stored origin.
"""

import base64
import contextlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "tests" / "integration"), str(REPO / "tests" / "e2e")]

import fake_provider  # noqa: E402
import matrix_standin  # noqa: E402
import signal_standin  # noqa: E402
import simplex_standin  # noqa: E402
import slack_standin  # noqa: E402
import teams_standin  # noqa: E402
import telegram_standin  # noqa: E402

# `main`'s checkout (HERMES_MAIN) and the directory holding it, its `baseline.env` and `b.sh`: this machine's
# reference tree, or the directory scripts/audit/main-setup.sh prepared on another one.
MAIN = Path(os.environ.get("HERMES_MAIN") or "/home/dev/workspaces/_refs/hermes-baseline")
REFS = MAIN.parent
BASELINE_ENV = REFS / "baseline.env"
# SDKs `main`'s adapters import that its venv lacks, at `main`'s pins (pyproject.toml extras).
OWN_SITE = REFS / "tmp/gateway/mainhome/site"
OWN_PINS = ["python-telegram-bot==22.8", "mautrix==0.21.1", "aiosqlite==0.22.1", "asyncpg==0.32.0",
            "aiohttp-socks==0.12.0", "python-socks==2.8.2"]
# Installed by the platforms lead; after `main`'s site-packages, so `main`'s own pins win.
SHARED_SITES = [REFS / "tmp/platforms/slack/site", REFS / "tmp/platforms/teams/site"]

PRODUCED = ["home", "sandbox", "simplex-files", "stored.json", "provider.jsonl", "gateway.stdout",
            "profile-create.log"]

TELEGRAM_TOKEN = "123456:main-home"
SIGNAL_ACCOUNT = "+15550000000"
# A Signal group id is 32 random bytes in base64; these bytes give one with `+`, `/` and `=`.
SIGNAL_GROUP = base64.b64encode(bytes(range(0xF8, 0x100)) + bytes(range(24))).decode()
WORK_CHAT = -4009
SLACK_BOT, SLACK_APP = "xoxb-main-home", "xapp-main-home"
TEAMS_SERVICE = "https://smba.trafficmanager.net/teams/"

# --- the shim: loaded into `main`'s process as `sitecustomize` -------------------------------------

_SHIM = r'''
"""Loaded by `main`'s interpreter at startup (tests/differential/main_home.py writes it)."""
import importlib.abc, os, sys

_HOOKS = {}

class _AfterImport(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        hook = _HOOKS.get(name)
        if hook is None:
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                break
        else:
            return None
        run = spec.loader.exec_module
        def exec_module(module, run=run, hook=hook):
            run(module)
            hook(module)
        spec.loader.exec_module = exec_module
        return spec

sys.meta_path.insert(0, _AfterImport())

SLACK = os.environ.get("MAINHOME_SLACK_API")

def _slack(module):
    cls = getattr(module, "AsyncBaseClient", None) or getattr(module, "BaseClient")
    init = cls.__init__
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        if self.base_url == "https://slack.com/api/":
            self.base_url = SLACK
    cls.__init__ = __init__

if SLACK:
    _HOOKS["slack_sdk.web.async_base_client"] = _slack
    _HOOKS["slack_sdk.web.base_client"] = _slack

INJECT = os.environ.get("MAINHOME_INJECT")

def _gateway(module):
    import asyncio, json, threading, types
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    runner_cls = module.GatewayRunner
    start = runner_cls.start
    sent = []

    async def teams(runner, activity):
        from gateway.config import Platform
        from microsoft_teams.api import MessageActivity
        adapter = runner.adapters[Platform("teams")]
        app = adapter._app
        if not getattr(app, "_mainhome_recorded", False):
            async def send(conversation_id, activity, *rest, **kw):
                sent.append({"conversation": conversation_id, "activity": str(activity)})
                return types.SimpleNamespace(id=str(1800000000000 + len(sent)))
            async def reply(conversation_id, reply_to, activity, *rest, **kw):
                return await send(conversation_id, activity)
            app.send, app.reply, app._mainhome_recorded = send, reply, True
        class Ctx:
            pass
        ctx = Ctx()
        ctx.activity = MessageActivity.model_validate(activity)
        ctx.conversation_ref = None
        await adapter._on_message(ctx)

    def serve(runner, loop):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, answer = 200, {"ok": True}
                try:
                    if self.path == "/teams":
                        asyncio.run_coroutine_threadsafe(teams(runner, body), loop).result(60)
                    elif self.path == "/sent":
                        answer = {"sent": list(sent)}
                except Exception as error:
                    status, answer = 500, {"error": repr(error)}
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with open(INJECT, "w") as fh:
            fh.write(str(server.server_address[1]))

    async def started(self, *args, **kwargs):
        ok = await start(self, *args, **kwargs)
        serve(self, asyncio.get_running_loop())
        return ok
    runner_cls.start = started

if INJECT:
    _HOOKS["gateway.run"] = _gateway
'''


def baseline_env() -> dict[str, str]:
    lines = BASELINE_ENV.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def main_python() -> str:
    site = next(p for p in baseline_env()["PYTHONPATH"].split(":") if p.endswith("site-packages"))
    return str(Path(site).parents[2] / "bin" / "python")


def ensure_sites() -> None:
    probe = [main_python(), "-c", "import telegram, mautrix, aiosqlite, asyncpg, aiohttp_socks, python_socks"]
    env = dict(os.environ, PYTHONPATH=str(OWN_SITE))
    if subprocess.run(probe, env=env, capture_output=True, check=False).returncode == 0:
        return
    subprocess.run(["uv", "pip", "install", "--target", str(OWN_SITE), "--python", main_python(), "--no-deps",
                    *OWN_PINS], check=True, env=dict(os.environ, UV_CACHE_DIR=str(REFS / "uv-cache")))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait(check: Callable[[], Any], timeout: float = 90, what: str = "") -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := check():
            return found
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what or check}")


# --- stand-ins, adjusted only where `main`'s SDK speaks a dialect the stand-in does not read --------


class TelegramStandIn(telegram_standin.StandIn):
    """The Bot API stand-in, also reading python-telegram-bot's form-encoded bodies (and its uploads, as the base
    reads them) and answering each send with the `date` and `from` a Bot API `Message` carries (PTB requires
    them)."""

    def _api(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        answer = super()._api(method, params)
        if method in telegram_standin._SENDS and answer.get("ok"):
            answer["result"] |= {"date": int(time.time()), "from": self.me,
                                 "chat": {"id": int(params["chat_id"]), "type": "private"}}
        return answer

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        base = super()._handler()
        standin = self

        class Handler(base):  # type: ignore[misc,valid-type]
            def do_POST(self) -> None:
                prefix = f"/bot{standin.token}/"
                if not self.path.startswith(prefix):
                    self._answer(404, {"ok": False, "error_code": 404, "description": "Not Found"})
                    return
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                kind = self.headers.get("Content-Type") or ""
                params: dict[str, Any] = {}
                if kind.startswith("application/x-www-form-urlencoded"):
                    for name, value in urllib.parse.parse_qsl(raw.decode(), keep_blank_values=True):
                        try:
                            params[name] = json.loads(value)
                        except ValueError:
                            params[name] = value
                elif kind.startswith("multipart/"):   # an upload: its file part kept as (filename, bytes)
                    params = telegram_standin._params(kind, raw)
                elif raw:
                    params = json.loads(raw)
                self._answer(200, standin._api(self.path[len(prefix):], params))

        return Handler


# --- `main`'s gateway process ---------------------------------------------------------------------


class Gateway:
    """`hermes gateway run` from `main`'s checkout in its environment, isolated under OUT."""

    def __init__(self, out: Path, home: Path, extra_env: dict[str, str]) -> None:
        self.out, self.home = out, home
        sandbox = out / "sandbox"
        for name in ("bin", "shim", "home", "xdg-config", "xdg-state", "xdg-cache", "xdg-data", "xdg-runtime",
                     "locks"):
            (sandbox / name).mkdir(parents=True, exist_ok=True)
        (sandbox / "xdg-runtime").chmod(0o700)
        fake = sandbox / "bin" / "systemctl"
        fake.write_text("#!/bin/sh\necho offline\nexit 1\n")
        fake.chmod(0o755)
        (sandbox / "shim" / "sitecustomize.py").write_text(_SHIM)
        self.inject_file = sandbox / "inject.port"
        env = {k: v for k, v in os.environ.items() if k not in (
            "PYTHONPATH", "VIRTUAL_ENV", "HERMES_HOME", "DBUS_SESSION_BUS_ADDRESS", "NOTIFY_SOCKET", "INVOCATION_ID")}
        env.update(baseline_env())
        env["PYTHONPATH"] = ":".join([str(sandbox / "shim"), str(OWN_SITE), env["PYTHONPATH"], *map(str, SHARED_SITES)])
        env.update({
            "HERMES_HOME": str(home), "BENCH_HOME": str(home), "HOME": str(sandbox / "home"),
            "XDG_CONFIG_HOME": str(sandbox / "xdg-config"), "XDG_STATE_HOME": str(sandbox / "xdg-state"),
            "XDG_CACHE_HOME": str(sandbox / "xdg-cache"), "XDG_DATA_HOME": str(sandbox / "xdg-data"),
            "XDG_RUNTIME_DIR": str(sandbox / "xdg-runtime"), "HERMES_GATEWAY_LOCK_DIR": str(sandbox / "locks"),
            "PATH": f"{sandbox / 'bin'}:{env['PATH']}", "TZ": "UTC", "NO_COLOR": "1",
            "HERMES_NO_UPDATE_CHECK": "1", "PYTHONUNBUFFERED": "1", "MAINHOME_INJECT": str(self.inject_file),
        })
        env.update(extra_env)
        self.env = env
        self.proc: subprocess.Popen[bytes] | None = None

    def hermes(self, *args: str, timeout: float = 180) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(Path(main_python()).parent / "hermes"), *args], env=self.env, cwd=MAIN,
                              capture_output=True, text=True, timeout=timeout, check=False, stdin=subprocess.DEVNULL)

    def python(self, code: str, payload: object) -> Any:
        proc = subprocess.run([main_python(), "-c", code], env=self.env, cwd=MAIN, input=json.dumps(payload),
                              capture_output=True, text=True, timeout=300, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"main's interpreter exited {proc.returncode}:\n{proc.stderr[-4000:]}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def start(self, ready: float = 180) -> None:
        self.inject_file.unlink(missing_ok=True)
        log = (self.out / "gateway.stdout").open("ab")
        self.proc = subprocess.Popen([str(Path(main_python()).parent / "hermes"), "gateway", "run"], env=self.env,
                                     cwd=MAIN, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True)

        def up() -> bool:
            if self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError(f"main's gateway exited {self.proc.returncode}; see {self.out / 'gateway.stdout'}")
            return self.inject_file.exists() and self.inject_file.read_text().strip().isdigit()

        wait(up, ready, "main's gateway to start")

    def inject(self, path: str, body: object) -> Any:
        port = self.inject_file.read_text().strip()
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                         method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"injector {path}: {error.read().decode(errors='replace')}") from None

    def stop(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        os.killpg(self.proc.pid, signal.SIGTERM)
        try:
            self.proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait(timeout=30)


# --- reading what `main` stored (read-only) --------------------------------------------------------


def databases(home: Path) -> list[Path]:
    return sorted([home / "state.db", *home.glob("profiles/*/state.db")])


def snapshot(home: Path) -> dict[str, Any]:
    """Routing rows, message count and each session's message count (`<db>|<session id>`) of every state.db,
    read-only."""
    routes: dict[str, str] = {}
    spoken: dict[str, int] = {}
    messages = children = compacted = 0
    for db in databases(home):
        if not db.exists():
            continue
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "gateway_routing" in tables:
                for scope, key, entry in conn.execute("SELECT scope, session_key, entry_json FROM gateway_routing"):
                    routes[f"{db}|{scope}|{key}"] = entry
            if "messages" in tables:
                messages += conn.execute("SELECT count(*) FROM messages").fetchone()[0]
                for session, count in conn.execute("SELECT session_id, count(*) FROM messages GROUP BY session_id"):
                    spoken[f"{db}|{session}"] = count
                compacted += conn.execute("SELECT count(*) FROM messages WHERE compacted").fetchone()[0]
            if "sessions" in tables:
                children += conn.execute(
                    "SELECT count(*) FROM sessions WHERE parent_session_id IS NOT NULL").fetchone()[0]
        finally:
            conn.close()
    return {"routes": routes, "messages": messages, "children": children, "compacted": compacted, "spoken": spoken}


_DUMP = r"""
import json, sqlite3, sys
from gateway.session import SessionSource, build_session_key
from gateway.config import Platform
job = json.load(sys.stdin)
COLUMNS = ["id", "session_key", "chat_id", "chat_type", "thread_id", "user_id", "display_name", "origin_json",
           "created_source", "parent_session_id", "ended_at", "end_reason", "lineage_root_id", "message_count",
           "source", "started_at", "title", "profile_name", "transport_profile", "transcript_revision"]
KEY_FIELDS = ["platform", "chat_type", "chat_id", "thread_id", "scope_id", "user_id", "user_id_alt",
              "prospective_thread_id", "shared_session", "profile"]

def recompute(origin, key):
    try:
        source = SessionSource.from_dict(origin)
    except Exception as error:
        return {"error": repr(error)}
    out = {"key": build_session_key(source, group_sessions_per_user=True, thread_sessions_per_user=False,
                                    profile=origin.get("profile"))}
    out["equal"] = out["key"] == key
    return out

def from_columns(row, platform):
    # The origin rebuilt from the sessions row's own chat columns (and its profile column), no origin_json.
    profile = row.get("profile_name")
    origin = {"platform": row.get("source") or platform, "chat_id": row["chat_id"], "chat_type": row["chat_type"],
              "thread_id": row["thread_id"], "user_id": row["user_id"],
              "profile": None if profile in (None, "default") else profile}
    return origin

result = {"databases": {}}
everywhere = {}
for db in job["databases"]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    have = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
    cols = [c for c in COLUMNS if c in have]
    sessions = {r["id"]: dict(r) for r in conn.execute(f"SELECT {', '.join(cols)} FROM sessions ORDER BY started_at")}
    for sid, row in sessions.items():
        if row.get("origin_json"):
            row["origin_json"] = json.loads(row["origin_json"])
        row["messages_stored"] = dict(zip(("all", "active", "compacted"), conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE active), count(*) FILTER (WHERE compacted) FROM messages"
            " WHERE session_id = ?", (sid,)).fetchone()))
        everywhere[sid] = (db, row)
    result["databases"][db] = {
        "sessions": list(sessions.values()), "columns_absent": sorted(set(COLUMNS) - have),
        "conversation_generations": [dict(r) for r in conn.execute("SELECT * FROM conversation_generations")],
        "routing": [(scope, key, json.loads(entry), updated) for scope, key, entry, updated in conn.execute(
            "SELECT scope, session_key, entry_json, updated_at FROM gateway_routing ORDER BY session_key")]}
for db, data in result["databases"].items():
    routes = []
    for scope, key, entry, updated in data.pop("routing"):
        origin = entry.get("origin") or {}
        where, row = everywhere.get(entry.get("session_id"), (None, None))
        routes.append({
            "db": db, "scope": scope, "session_key": key, "updated_at": updated, "entry_json": entry,
            "origin_has": {f: (f in origin) for f in KEY_FIELDS},
            "recomputed_from_origin": recompute(origin, key),
            "session_db": where, "session_row": row,
            "recomputed_from_session_origin_json":
                recompute(row["origin_json"], key) if row and row.get("origin_json") else None,
            "recomputed_from_session_columns":
                recompute(from_columns(row, origin.get("platform")), key) if row and row.get("chat_id") else None,
        })
    data["routes"] = routes
print(json.dumps(result, default=str))
"""


# --- the chats ---------------------------------------------------------------------------------------


class World:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.home = out / "home"
        self.chats: list[dict[str, Any]] = []
        self.telegram = TelegramStandIn(TELEGRAM_TOKEN)
        self.signal = signal_standin.StandIn(SIGNAL_ACCOUNT)
        (out / "simplex-files").mkdir(parents=True, exist_ok=True)
        self.simplex = simplex_standin.StandIn(out / "simplex-files")
        self.matrix = matrix_standin.StandIn()
        self.slack = slack_standin.StandIn(SLACK_BOT, SLACK_APP)
        self.teams_port = free_port()
        self.provider = fake_provider.serve([], out / "provider.jsonl", aux_text="Fake summary of the talk so far.")
        self.matrix.room("!dm:example.org", {"@alice:example.org": "Alice"})
        self.matrix.direct = {"@alice:example.org": ["!dm:example.org"]}
        self.matrix.room("!team:example.org", {"@alice:example.org": "Alice", "@bob:example.org": "Bob"}, name="Team")

    def close(self) -> None:
        for closer in (self.telegram.close, self.signal.close, self.simplex.close, self.matrix.close,
                       self.slack.close, self.provider.shutdown):
            with contextlib.suppress(Exception):
                closer()

    def env(self) -> dict[str, str]:
        return {
            "GATEWAY_ALLOW_ALL_USERS": "true",
            "TELEGRAM_BOT_TOKEN": TELEGRAM_TOKEN, "TELEGRAM_REQUIRE_MENTION": "false",
            "HERMES_TELEGRAM_DISABLE_FALLBACK_IPS": "1",
            "SIGNAL_HTTP_URL": self.signal.url, "SIGNAL_ACCOUNT": SIGNAL_ACCOUNT,
            "SIGNAL_GROUP_ALLOWED_USERS": SIGNAL_GROUP, "SIGNAL_REQUIRE_MENTION": "false",
            "SIMPLEX_WS_URL": self.simplex.url, "SIMPLEX_GROUP_ALLOWED": "*",
            "MATRIX_HOMESERVER": self.matrix.url, "MATRIX_ACCESS_TOKEN": matrix_standin.TOKEN,
            "MATRIX_USER_ID": matrix_standin.BOT, "MATRIX_REQUIRE_MENTION": "false",
            "SLACK_BOT_TOKEN": SLACK_BOT, "SLACK_APP_TOKEN": SLACK_APP, "SLACK_REQUIRE_MENTION": "false",
            "TEAMS_CLIENT_ID": teams_standin.APP_ID, "TEAMS_CLIENT_SECRET": teams_standin.SECRET,
            "TEAMS_TENANT_ID": teams_standin.TENANT, "TEAMS_HOST": "127.0.0.1", "TEAMS_PORT": str(self.teams_port),
            "TEAMS_REQUIRE_MENTION": "false",
        }

    def write_home(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        port = self.provider.server_address[1]
        config = {
            "model": {"provider": "custom", "default": "fake-model", "base_url": f"http://127.0.0.1:{port}/v1",
                      "context_length": 256000},
            "platforms": {"telegram": {"enabled": True, "extra": {
                "base_url": f"{self.telegram.url}/bot", "base_file_url": f"{self.telegram.url}/file/bot"}}},
            # One Telegram group is served by the profile `work` through the default profile's bot.
            "gateway": {"profile_routes": [{"name": "work-group", "platform": "telegram",
                                            "chat_id": str(WORK_CHAT), "profile": "work"}]},
        }
        (self.home / "config.yaml").write_text(json.dumps(config, indent=2) + "\n")   # JSON is YAML
        (self.home / ".env").write_text("".join(f"{k}={v}\n" for k, v in self.env().items()))

    def turn(self, label: str, path: str, event: Any, send: Callable[[], Any], sent: Callable[[], int],
             *, stored: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None) -> None:
        """Deliver one event and wait until `main` answered it and stored the turn (or `stored` holds)."""
        before, sends = snapshot(self.home), sent()
        send()
        wait(lambda: sent() > sends, 120, f"{label}: a reply")
        done = stored or (lambda b, a: a["messages"] >= b["messages"] + 2)
        wait(lambda: done(before, snapshot(self.home)), 120, f"{label}: the stored turn")
        time.sleep(0.5)
        after = snapshot(self.home)
        touched = sorted(k for k, v in after["routes"].items() if before["routes"].get(k) != v)
        # `main` sometimes rewrites an earlier chat's row while this turn runs (seen for the Telegram group and
        # Signal DM rows, under load): when this turn also wrote a row of its own, the earlier chat's is not this
        # chat's route.
        owned = {key for chat in self.chats for key in chat["routes_touched"]}
        if len(touched) > 1 and (fresh := [key for key in touched if key not in owned]):
            touched = fresh
        # Under load an earlier chat's row can be rewritten during this turn while this turn writes a row an earlier
        # chat already owns (MP8: "matrix thread" touched alice's group row, its own conversation, and bob's): this
        # chat's route is the one naming the session this turn stored its messages in.
        spoke = {key for key, count in after["spoken"].items() if count > before["spoken"].get(key, 0)}
        if len(touched) > 1 and (mine := [key for key in touched
                                          if f"{key.split('|', 1)[0]}|{_session_of(after['routes'][key])}" in spoke]):
            touched = mine
        self.chats.append({"chat": label, "path": path, "event": event, "routes_touched": touched})
        print(f"{label}: {touched}", flush=True)


def _session_of(entry: str) -> str:
    try:
        return str(json.loads(entry).get("session_id"))
    except (ValueError, AttributeError):
        return ""


def telegram_chats(world: World) -> None:
    tg = world.telegram

    def say(label: str, text: str, stored: Any = None, **kw: Any) -> None:
        captured: dict[str, Any] = {}

        def send() -> None:
            message_id = tg.user_says(text, **kw)
            with tg.lock:
                pool = tg.updates + tg.delivered
            captured.update(next(u for u in pool if u["message"]["message_id"] == message_id))

        world.turn(label, "standin", captured, send, lambda: len(tg.sent()), stored=stored)

    say("telegram dm", "hello from a dm", chat=111, user=111)
    say("telegram group", "hello group", chat=-4001, chat_type="group", user=111)
    say("telegram forum topic", "hello topic", chat=-1002001, chat_type="supergroup", user=111, thread=77,
        forum=True)
    for n in range(1, 11):
        # Long turns, so the summary is smaller than what it replaces (else `main` keeps the original).
        say(f"telegram compressed dm (turn {n})", f"turn {n} of a talk to compress: " + "words to fold " * 300,
            chat=222, user=222)
    say("telegram compressed dm (/compress)", "/compress", chat=222, user=222,
        stored=lambda b, a: a["children"] > b["children"] or a["compacted"] > b["compacted"])
    say("telegram group served by profile work", "hello work", chat=WORK_CHAT, chat_type="group", user=111)


def signal_chats(world: World) -> None:
    sig = world.signal
    stamp = iter(range(1_760_000_000_000, 1_760_000_900_000, 1000))

    def say(label: str, envelope: dict[str, Any]) -> None:
        world.turn(label, "standin", envelope, lambda: sig.push(envelope), lambda: len(sig.sent()))

    say("signal dm", signal_standin.StandIn.dm("hello on signal", ts=next(stamp)))
    group = {"groupId": SIGNAL_GROUP, "groupName": "Team"}
    say("signal group (alice)", signal_standin.StandIn.dm("hello group", ts=next(stamp), groupInfo=group))
    say("signal group (bob)", signal_standin.StandIn.dm(
        "hello group from bob", ts=next(stamp), groupInfo=group, number="+15550002222",
        uuid="8f7e6d5c-0000-4000-8000-000000000002"))


def simplex_chats(world: World) -> None:
    sx = world.simplex
    ids = iter(range(5000, 6000))

    def say(label: str, item: dict[str, Any]) -> None:
        world.turn(label, "standin", item, lambda: sx.push(item), lambda: len(sx.sent()))

    say("simplex contact dm", sx.item(sx.direct(), "hello on simplex", item_id=next(ids)))
    say("simplex group", sx.item(sx.group(), "hello simplex group", item_id=next(ids), member="m-alice"))


def matrix_chats(world: World) -> None:
    mx = world.matrix
    mx.listening(60)
    captured: dict[str, str] = {}

    def say(label: str, room: str, sender: str, body: str, **content: Any) -> None:
        event = {"room_id": room, "sender": sender, "content": {"msgtype": "m.text", "body": body, **content}}

        def send() -> None:
            captured[label] = mx.say(room, sender, body, **content)

        world.turn(label, "standin", event, send, lambda: len(mx.messages()))

    say("matrix dm", "!dm:example.org", "@alice:example.org", "hello on matrix")
    say("matrix group (alice)", "!team:example.org", "@alice:example.org", "hello team")
    say("matrix group (bob)", "!team:example.org", "@bob:example.org", "hello team from bob")
    root = captured["matrix group (alice)"]
    say("matrix thread", "!team:example.org", "@alice:example.org", "a threaded reply",
        **{"m.relates_to": {"rel_type": "m.thread", "event_id": root, "is_falling_back": True,
                            "m.in_reply_to": {"event_id": root}}})


def slack_chats(world: World) -> None:
    sl = world.slack
    wait(lambda: sl._socket is not None, 60, "slack socket mode")
    captured: dict[str, str] = {}

    def say(label: str, text: str, **kw: Any) -> None:
        def send() -> None:
            captured[label] = sl.user_says(text, **kw)

        world.turn(label, "standin", {"text": text, "team": slack_standin.TEAM, **kw}, send,
                   lambda: len(sl.sent("chat.postMessage")))

    say("slack dm", "hello on slack", channel="D1", channel_type="im", user="U1")
    say("slack channel", "hello channel", channel="C1", channel_type="channel", user="U1")
    say("slack thread", "a thread reply", channel="C1", channel_type="channel", user="U1",
        thread_ts=captured["slack channel"])


def teams_chats(world: World, gateway: Gateway) -> None:
    def sent() -> int:
        return len(gateway.inject("/sent", {})["sent"])

    def say(label: str, activity: dict[str, Any]) -> None:
        world.turn(label, "handler", activity, lambda: gateway.inject("/teams", activity), sent)

    act = teams_standin.activity
    say("teams personal", act("hello on teams", conversation="a:1AbcPersonalChatId", kind="personal",
                              message_id="1700000000101", service_url=TEAMS_SERVICE))
    say("teams channel", act("hello channel", conversation="19:chan@thread.tacv2;messageid=1700000000500",
                             kind="channel", message_id="1700000000501", service_url=TEAMS_SERVICE,
                             channelData={"tenant": {"id": teams_standin.TENANT},
                                          "team": {"id": "19:team@thread.tacv2"},
                                          "channel": {"id": "19:chan@thread.tacv2"}}))
    say("teams group chat", act("hello group chat", conversation="19:group_x@thread.v2", kind="groupChat",
                                message_id="1700000000601", service_url=TEAMS_SERVICE))


def run(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name in PRODUCED:   # only what this builder makes: OUT may also hold OWN_SITE
        path = out / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    ensure_sites()
    world = World(out)
    world.write_home()
    gateway = Gateway(out, world.home, {"MAINHOME_SLACK_API": f"{world.slack.url}/api/"})
    steps = {"telegram": lambda: telegram_chats(world), "signal": lambda: signal_chats(world),
             "simplex": lambda: simplex_chats(world), "matrix": lambda: matrix_chats(world),
             "slack": lambda: slack_chats(world), "teams": lambda: teams_chats(world, gateway)}
    only = [name for name in os.environ.get("MAINHOME_ONLY", "").split(",") if name]   # a debugging aid
    profile = gateway.hermes("profile", "create", "work", "--clone", "--no-alias")
    (out / "profile-create.log").write_text(profile.stdout + profile.stderr)
    if profile.returncode != 0:
        raise RuntimeError(f"hermes profile create work: {profile.stderr[-2000:]}")
    try:
        gateway.start()
        for name, step in steps.items():
            if not only or name in only:
                step()
    finally:
        gateway.stop()
        world.close()
    dump = gateway.python(_DUMP, {"databases": [str(db) for db in databases(world.home) if db.exists()]})
    routes = {f"{r['db']}|{r['scope']}|{r['session_key']}": r
              for data in dump["databases"].values() for r in data.pop("routes")}
    chats = []
    for chat in world.chats:
        found = [routes[key] for key in chat.pop("routes_touched") if key in routes]
        chats.append(chat | {"routes": found})
    stored = {
        "home": str(world.home),
        "how": {"standin": "main's `hermes gateway run`, the adapter connected to its platform stand-in",
                "handler": "main's `hermes gateway run`; the event handed to main's own adapter handler in-process"},
        "chats": chats,
        "databases": dump["databases"],
        "sessions_json": {str(path.relative_to(world.home)): json.loads(path.read_text())
                          for path in sorted(world.home.glob("**/sessions/sessions.json"))},
    }
    (out / "stored.json").write_text(json.dumps(stored, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
