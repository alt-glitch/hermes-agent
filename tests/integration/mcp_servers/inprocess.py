"""An MCP server that lives in the test process, for state machines that need thousands of connects.

`World` is one server's behaviour, which a test changes between steps: up, or refusing connects
the way a real failure looks to the client (a reset connection, a 401, a missing executable). Its
`transport(config)` is what a `Connection` opens per attempt; it answers the protocol from a thread
as a real server would, counts every `tools/call` execution by the call's `nonce` argument, and can
die after running a call but before answering it (the in-flight death of TS15).
"""
from __future__ import annotations

import errno
import threading
from collections import Counter
from collections.abc import Mapping
from typing import Any

from hermes.tools.mcp.client.jsonrpc import Closed, Deliver, Fail, HttpRefused


def tool(name: str, read_only: bool = False) -> dict[str, Any]:
    return {"name": name, "description": f"The {name} tool.",
            "inputSchema": {"type": "object", "properties": {"nonce": {"type": "integer"}}},
            **({"annotations": {"readOnlyHint": True}} if read_only else {})}


class World:
    def __init__(self, tools: list[dict[str, Any]] | None = None) -> None:
        self.mode = "up"                     # up | transient | auth | permanent
        self.tools = list(tools or [tool("write"), tool("read", read_only=True)])
        self.executions: Counter[int] = Counter()
        self.attempts = 0
        self.alive: list[InProcess] = []
        self.most_alive = 0
        self.drop_next_call = False
        self.lock = threading.Lock()

    def transport(self, _config: Any) -> InProcess:
        return InProcess(self)

    def kill(self) -> None:
        with self.lock:
            live = list(self.alive)
        for t in live:
            t.die()

    def add_tool(self, entry: dict[str, Any]) -> None:
        with self.lock:
            self.tools.append(entry)
            live = list(self.alive)
        for t in live:
            t.push({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})


class InProcess:
    def __init__(self, world: World) -> None:
        self.world = world
        self.deliver: Deliver | None = None
        self.fail: Fail | None = None
        self.dead = False

    def start(self, deliver: Deliver, fail: Fail) -> None:
        w = self.world
        with w.lock:
            w.attempts += 1
            mode = w.mode
            if mode == "up":
                w.alive.append(self)
                w.most_alive = max(w.most_alive, len(w.alive))
        if mode == "transient":
            raise Closed("connection refused")
        if mode == "auth":
            raise HttpRefused(401, "unauthorized", sent=False)
        if mode == "permanent":
            raise FileNotFoundError(errno.ENOENT, "missing executable 'standin' (not found on PATH)")
        self.deliver, self.fail = deliver, fail

    def push(self, message: Mapping[str, Any]) -> None:
        if not self.dead and self.deliver is not None:
            self.deliver(message)

    def die(self) -> None:
        with self.world.lock:
            if self.dead:
                return
            self.dead = True
            if self in self.world.alive:
                self.world.alive.remove(self)
        if self.fail is not None:
            self.fail(None, Closed("the server went away"))

    def close(self) -> None:
        with self.world.lock:
            self.dead = True
            if self in self.world.alive:
                self.world.alive.remove(self)

    def send(self, message: Mapping[str, Any]) -> None:
        if self.dead:
            raise Closed("the server went away")
        if "method" in message and "id" in message:
            threading.Thread(target=self._answer, args=(dict(message),), daemon=True).start()

    def _answer(self, message: dict[str, Any]) -> None:
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            result: Any = {"protocolVersion": params.get("protocolVersion"), "capabilities": {"tools": {}},
                           "serverInfo": {"name": "in-process", "version": "1"}}
        elif method == "tools/list":
            with self.world.lock:
                result = {"tools": list(self.world.tools)}
        elif method == "tools/call":
            nonce = int((params.get("arguments") or {}).get("nonce") or 0)
            with self.world.lock:
                self.world.executions[nonce] += 1
                drop, self.world.drop_next_call = self.world.drop_next_call, False
            if drop:
                self.die()
                return
            result = {"content": [{"type": "text", "text": f"ran {params.get('name')} {nonce}"}]}
        else:
            result = {}
        self.push({"jsonrpc": "2.0", "id": message["id"], "result": result})
