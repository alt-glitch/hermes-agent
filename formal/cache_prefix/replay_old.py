"""Replay the CachePrefixOld counterexamples on the real baseline code (770108ef16).

Every case drives a real AIAgent through AIAgent.run_conversation against a local fake
OpenAI-compatible provider that records the body of every chat request. A case is one TLC trace;
each TLC action is one step. After each request the step prints the tool names of tools[] and
short sha256 digests of the tools[] bytes and of the system message, as the provider received them.

  case         cfg                              model says
  late_mcp     CachePrefixOld.cfg               PrefixStable breaks (the main counterexample)
  bot_chat     CachePrefixOld_BotChat.cfg       PrefixStable breaks
  flip_relist  CachePrefixOld_FlipRelist.cfg    PrefixStable breaks
  flip_alone   CachePrefixOld_FlipRelist.cfg    holds on this path (the old freeze works alone),
               CachePrefixOld_Reachable.cfg     and LateToolReachable breaks (the freeze's price)
  restart      CachePrefixOld_Restart.cfg       PrefixStable breaks

Patched, and only these (true externals):
  * the provider: a local HTTP server stands in for the model API (no network);
  * the MCP server: a local stdio server (one tool) built on the installed MCP SDK; it sends
    notifications/tools/list_changed when the replay touches a trigger file;
  * the clock behind the 30 s check_fn cache (tools.registry and tools.schemas read
    time.monotonic through their module binding; the replay moves it 31 s forward).
The MCP server is configured with `protocol: legacy` (a documented config key): under the default
`protocol: auto` this SDK's unsolicited list_changed never reached Hermes's handler in this setup.

Each case runs in its own child process (the tool registry is process-global) with its own
HERMES_HOME and HERMES_RUNTIME_DIR under BENCH_HOME; `restart` uses two processes on one home.
"""
import argparse
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve()
BENCH = Path(os.environ["HERMES_HOME"]).resolve()
if "/_refs/tmp/" not in str(BENCH):
    sys.exit(f"refusing to write into {BENCH}: point BENCH_HOME at a scratch dir")

MCP_SERVER = '''"""Local stdio MCP server: one tool; sends tools/list_changed when a trigger file appears."""
import asyncio, sys
from pathlib import Path
from mcp.server import MCPServer

TRIGGER = Path(sys.argv[1])


class Server(MCPServer):
    _watching = False

    async def _handle_list_tools(self, ctx, params):
        if not Server._watching:
            Server._watching = True
            session = ctx.session

            async def watch():
                while True:
                    await asyncio.sleep(0.05)
                    if TRIGGER.exists():
                        TRIGGER.unlink()
                        await session.send_tool_list_changed()

            asyncio.get_running_loop().create_task(watch())
        return await super()._handle_list_tools(ctx, params)


server = Server("srv")


@server.tool(name="lookup", description="Look up a record by key.")
def lookup(key: str) -> str:
    return f"record:{key}"


if __name__ == "__main__":
    server.run(transport="stdio")
'''

TOOLSETS = ["file", "browser-cdp", "mcp-srv"]


# ----------------------------------------------------------------------------- fake provider
def digest(obj) -> str:
    raw = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:10]


def summary(body) -> dict:
    system = next((m.get("content") for m in body["messages"] if m.get("role") == "system"), "")
    return {"tools": [t["function"]["name"] for t in body["tools"]],
            "tools_sha": digest(body["tools"]), "sys_sha": digest(system or "")}


class Provider(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    log: dict = {}

    def log_message(self, *a):
        pass

    def _json(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/_log/"):
            return self._json(Provider.log.get(self.path[len("/_log/"):], []))
        self._json({"object": "list", "data": [{"id": "fake-model", "object": "model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        key = self.headers.get("Authorization", "").removeprefix("Bearer sk-")
        if self.path.endswith("/chat/completions") and body.get("tools"):
            Provider.log.setdefault(key, []).append(summary(body))
        if not body.get("stream"):
            return self._json({"id": "c", "object": "chat.completion", "created": 0, "model": "fake-model",
                               "choices": [{"index": 0, "finish_reason": "stop",
                                            "message": {"role": "assistant", "content": "Title"}}],
                               "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for delta, finish in (({"role": "assistant", "content": ""}, None), ({"content": "ok"}, None), ({}, "stop")):
            chunk = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "fake-model",
                     "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


# ----------------------------------------------------------------------------- child: one process
class Child:
    def __init__(self, case, port):
        logging.disable(logging.CRITICAL)
        self.case, self.port = case.split(":")[0], port
        self.home = Path(os.environ["HERMES_HOME"])
        self.trigger = self.home / "list_changed.trigger"
        self.n = 0
        from persistence_assembly import open_persistence, profile_scope
        self.persistence = open_persistence(profile_scope(), eager=True)

    def say(self, n, action, text):
        print(f"  {n}. {action}: {text}", flush=True)

    def agent(self, session_id=None):
        from run_agent import AIAgent
        self.ai = AIAgent(base_url=f"http://127.0.0.1:{self.port}/v1", api_key=f"sk-{self.case}", model="fake-model",
                          provider="custom", quiet_mode=True, skip_context_files=True, enabled_toolsets=TOOLSETS,
                          skip_background_review=True, persistence=self.persistence, platform="cli",
                          **({"session_id": session_id} if session_id else {}))
        return self.ai

    def connect_mcp(self):
        from tools.mcp.manager import register_mcp_servers
        from tools.registry import registry
        before = registry._generation
        names = register_mcp_servers({"srv": {"command": sys.executable,
                                               "args": [str(self.home.parent / "mcp_server.py"), str(self.trigger)],
                                               "protocol": "legacy"}})
        return names, before, registry._generation

    def request(self, n, history, text):
        result = self.ai.run_conversation(text, conversation_history=history)
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/_log/{self.case}") as r:
            last = json.loads(r.read())[-1]
        self.say(n, "RequestSent", f"run_conversation({text!r}) -> POST /v1/chat/completions: "
                 f"tools[] = {last['tools']} (tools sha {last['tools_sha']}, system sha {last['sys_sha']})")
        return result["messages"]

    # late_mcp: Init (MCP server not connected yet) -> RequestSent -> McpServerConnects -> RequestSent
    def late_mcp(self):
        self.agent()
        hist = self.request(1, [], "first message")
        names, g0, g1 = self.connect_mcp()
        self.say(2, "McpServerConnects", f"tools.mcp.manager.register_mcp_servers: server 'srv' connected late, "
                 f"registered {names} (MCP tools defer behind tool_search); registry._generation {g0} -> {g1}")
        self.request(3, hist, "second message")

    # bot_chat: Init (MCP up, Bot Chat on a Bot-Mode install) -> RequestSent -> SessionTitleChanges -> RequestSent
    def bot_chat(self):
        from persistence.conversation.sessions import NewSession, SessionId
        (self.home / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    title: Researcher\n")
        sid = SessionId("bot-chat-session")
        self.persistence.sessions.create(NewSession(session_id=sid, source="cli", cwd=os.getcwd()))
        self.persistence.sessions.set_title(sid, "Bot Chat")
        self.connect_mcp()
        print(f"     setup: profile.yaml carries ui_meta['hermes-bots'] (is_bot_mode_managed); session "
              f"{sid} titled 'Bot Chat' (as `hermes chat -c \"Bot Chat\" --create-if-missing`); MCP server up")
        self.agent(session_id=sid)
        hist = self.request(1, [], "first message")
        rename = subprocess.run([sys.executable, "-m", "hermes_cli.main", "sessions", "rename", sid, "Planning"],
                                capture_output=True, text=True, env=os.environ.copy(), timeout=120)
        self.say(2, "SessionTitleChanges", f"`hermes sessions rename {sid} Planning` (another process, "
                 f"hermes_cli/sessions_cmd.py:_cmd_rename): {rename.stdout.strip() or rename.stderr.strip()[-200:]}")
        self.request(3, hist, "second message")

    # flip_relist: Init (MCP up) -> RequestSent -> CheckFnFlips -> McpSendsListChanged -> RequestSent
    # flip_alone:  Init (MCP up) -> RequestSent -> CheckFnFlips -> RequestSent
    def flip(self, relist):
        import tools.registry as registry_mod
        import tools.schemas as schemas_mod
        from hermes_cli.config import reload_env
        from tools.browser_cdp_tool import _browser_cdp_check
        from tools.registry import registry

        class Clock:  # moves time.monotonic only, for the 30 s check_fn cache
            offset = 0.0

            def monotonic(self):
                return time.monotonic() + self.offset

            def __getattr__(self, name):
                return getattr(time, name)

        clock = Clock()
        registry_mod.time = clock
        schemas_mod.time = clock
        self.connect_mcp()
        self.agent()
        hist = self.request(1, [], "first message")
        before = _browser_cdp_check()
        (self.home / ".env").write_text("BROWSER_CDP_URL=http://127.0.0.1:9222\n")
        reload_env()
        clock.offset += 31
        self.say(2, "CheckFnFlips", f"BROWSER_CDP_URL added to .env, bare `/reload` (hermes_cli/config.py:reload_env), "
                 f"31 s later the cached check_fn verdict expires: browser_cdp check {before} -> {_browser_cdp_check()}")
        n = 3
        if relist:
            g0 = registry._generation
            self.trigger.write_text("x")
            for _ in range(200):
                if registry._generation != g0:
                    break
                time.sleep(0.05)
            time.sleep(0.3)
            self.say(n, "McpSendsListChanged", f"server sends notifications/tools/list_changed (same tool list); "
                     f"MCPServerTask._refresh_tools re-registers it: registry._generation {g0} -> {registry._generation}")
            n += 1
        self.request(n, hist, "second message")
        if not relist:  # LateToolReachable: can the session reach the tool the flip made available?
            from tools.deferral import resolve_underlying_call, session_tool_names
            listed = "browser_cdp" in session_tool_names(self.ai.tools)
            _name, _args, error = resolve_underlying_call({"name": "browser_cdp", "arguments": {}},
                                                          session_tool_names(self.ai.tools))
            print(f"     LateToolReachable check: browser_cdp available={_browser_cdp_check()}, in tools[]={listed}, "
                  f"tool_call(name='browser_cdp') -> {('refused: ' + error[:110]) if error else 'dispatched'}")
            (self.home / "reachable").write_text("breaks" if not listed and error else "holds")

    # restart: Init (MCP up) -> RequestSent -> ProcessRestarts (MCP not reconnected yet) -> RequestSent
    def restart_first(self):
        self.connect_mcp()
        ai = self.agent()
        self.request(1, [], "first message")
        (self.home / "session_id").write_text(ai.session_id)

    def restart_second(self):
        from persistence.conversation.sessions import SessionId
        sid = (self.home / "session_id").read_text()
        hist = [m.as_openai_message() for m in self.persistence.messages.read_conversation(SessionId(sid))]
        self.say(2, "ProcessRestarts", f"new process resumes session {sid} ({len(hist)} messages read back from "
                 f"state.db); the MCP server has not finished connecting")
        self.agent(session_id=sid)
        self.request(3, hist, "second message")


def child_main(case, port):
    child = Child(case, port)
    {"late_mcp": child.late_mcp, "bot_chat": child.bot_chat,
     "flip_relist": lambda: child.flip(True), "flip_alone": lambda: child.flip(False),
     "restart:1": child.restart_first, "restart:2": child.restart_second}[case]()
    os._exit(0)  # MCP server threads and the gateway client would otherwise hold the process


# ----------------------------------------------------------------------------- parent
CASES = [  # (case, cfg, processes, model verdict for the last two requests)
    ("late_mcp", "CachePrefixOld.cfg", ["late_mcp"], "breaks"),
    ("bot_chat", "CachePrefixOld_BotChat.cfg", ["bot_chat"], "breaks"),
    ("flip_relist", "CachePrefixOld_FlipRelist.cfg", ["flip_relist"], "breaks"),
    ("flip_alone", "CachePrefixOld_FlipRelist.cfg + _Reachable.cfg", ["flip_alone"], "holds"),
    ("restart", "CachePrefixOld_Restart.cfg", ["restart:1", "restart:2"], "breaks"),
]


def run_child(proc_case, home, port):
    env = dict(os.environ, HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home) + "-runtime")
    out = subprocess.run([sys.executable, str(HERE), "--child", proc_case, str(port)], env=env,
                         capture_output=True, text=True, timeout=300)
    sys.stdout.write(out.stdout)
    if out.returncode != 0:
        sys.stdout.write(out.stderr[-3000:])
    return out.returncode == 0


def main():
    BENCH.mkdir(parents=True, exist_ok=True)
    (BENCH / "mcp_server.py").write_text(MCP_SERVER)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    broke, mismatched = [], []
    for case, cfg, procs, model in CASES:
        home = BENCH / case
        home.mkdir(parents=True, exist_ok=True)
        print(f"{case} ({cfg}; the model says the prefix {model} on this path)", flush=True)
        ok = all(run_child(p, home, port) for p in procs)
        reqs = Provider.log.get(case, [])
        if not ok or len(reqs) < 2:
            print(f"     no verdict: the case did not complete ({len(reqs)} requests recorded)")
            mismatched.append(case)
            continue
        a, b = reqs[-2], reqs[-1]
        changed = [what for what, key in (("tools[]", "tools_sha"), ("system prompt", "sys_sha")) if a[key] != b[key]]
        added = [t for t in b["tools"] if t not in a["tools"]]
        dropped = [t for t in a["tools"] if t not in b["tools"]]
        seen = "breaks" if changed else "holds"
        print(f"     => {' and '.join(changed) + ' bytes changed' if changed else 'prefix bytes identical'}"
              f" between the last two requests; no compression, no documented reset"
              f"{f'; added {added}' if added else ''}{f'; dropped {dropped}' if dropped else ''}"
              f"{'' if seen == model else '  [DIFFERS FROM THE MODEL]'}")
        (broke if seen == "breaks" else []).append(case)
        if seen != model:
            mismatched.append(case)
        if (home / "reachable").exists():
            reach = (home / "reachable").read_text()
            print(f"     => LateToolReachable {reach} (CachePrefixOld_Reachable.cfg: the model says it breaks)"
                  f"{'' if reach == 'breaks' else '  [DIFFERS FROM THE MODEL]'}")
            if reach != "breaks":
                mismatched.append(case + ":reachable")
    if mismatched or "late_mcp" not in broke:
        print(f"NOT REPRODUCED: PrefixStable (cases off the model: {', '.join(mismatched) or 'none'})")
        sys.exit(1)
    print(f"REPRODUCED: PrefixStable broken on the real baseline in {', '.join(broke)}: tools[] bytes changed "
          f"between consecutive requests of one conversation with no compression or documented reset "
          f"(and LateToolReachable broken in flip_alone, where the old freeze holds the bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", nargs=2, metavar=("CASE", "PORT"))
    args = parser.parse_args()
    if args.child:
        child_main(args.child[0], int(args.child[1]))
    else:
        main()
