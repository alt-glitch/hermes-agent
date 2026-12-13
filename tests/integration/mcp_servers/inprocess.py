"""An MCP server that lives in the test process, for state machines that need thousands of connects.

`World` is one server's behaviour, which a test changes between steps: up, or refusing connects
the way a real failure looks to the client (a reset connection, a 401, a missing executable). Its
`transport(plan, live)` is the opener a `Connection` uses per attempt: it yields the SDK's stream pair
and answers the protocol from a task on the client's loop, as a real server would; it counts every
`tools/call` execution by the call's `nonce` argument, and can die after running a call but before
answering it (the in-flight death of TS15).

A test also schedules the server against the client, so an interleaving is an input, not luck:
`hold()` makes the next handshakes wait at `initialize` until `release()` (an attempt in progress
for as long as the test wants), and `die_after_listing` makes the next handshake answer its last
request and die before the client can go live with it.
"""

import asyncio
import contextlib
import errno
import threading
from collections import Counter
from collections.abc import AsyncIterator, Mapping
from typing import Any

import anyio
from mcp import types
from mcp.shared.message import SessionMessage

from hermes.tools.mcp.client.attempt import Closed, Refused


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
        self.die_after_listing = False
        self.gate = threading.Event()
        self.gate.set()
        self.lock = threading.Lock()

    @property
    def held(self) -> bool:
        return not self.gate.is_set()

    def hold(self) -> None:
        self.gate.clear()

    def release(self) -> None:
        self.gate.set()

    def transport(self, _plan: Any, _live: Any = None) -> contextlib.AbstractAsyncContextManager[tuple[Any, Any]]:
        return self._open()

    @contextlib.asynccontextmanager
    async def _open(self) -> AsyncIterator[tuple[Any, Any]]:
        with self.lock:
            self.attempts += 1
            mode = self.mode
        if mode == "transient":
            raise Closed("connection refused")
        if mode == "auth":
            raise Refused(401, "unauthorized")
        if mode == "permanent":
            raise FileNotFoundError(errno.ENOENT, "missing executable 'standin' (not found on PATH)")
        to_client, client_reads = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        client_writes, to_server = anyio.create_memory_object_stream[SessionMessage](32)
        conn = InProcess(self, asyncio.get_running_loop(), to_client)
        with self.lock:
            self.alive.append(conn)
            self.most_alive = max(self.most_alive, len(self.alive))
        try:
            async with anyio.create_task_group() as tg:
                tg.start_soon(conn.serve, to_server)
                try:
                    yield client_reads, client_writes
                finally:
                    tg.cancel_scope.cancel()
        finally:
            conn.close()
            conn.seen.set()

    def kill(self) -> None:
        """Every connection dies; from the test's thread, returns once each client has seen its end
        (a death the next step can rely on, as the old stand-in's synchronous failure was)."""
        with self.lock:
            live = list(self.alive)
        for t in live:
            t.die()
        for t in live:
            if not t.on_loop():
                t.seen.wait(5.0)

    def add_tool(self, entry: dict[str, Any]) -> None:
        with self.lock:
            self.tools.append(entry)
            live = list(self.alive)
        for t in live:
            t.push({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})


class InProcess:
    def __init__(self, world: World, loop: asyncio.AbstractEventLoop, out: Any) -> None:
        self.world, self.loop, self.out = world, loop, out
        self.dead = False
        self.seen = threading.Event()        # the client has torn this transport down

    def on_loop(self) -> bool:
        with contextlib.suppress(RuntimeError):
            return asyncio.get_running_loop() is self.loop
        return False

    def close(self) -> None:
        with self.world.lock:
            self.dead = True
            if self in self.world.alive:
                self.world.alive.remove(self)

    def die(self) -> None:
        """The server goes away: its end of the stream closes (the client reads EOF)."""
        self.close()
        with contextlib.suppress(RuntimeError):
            self.loop.call_soon_threadsafe(self.out.close)

    def push(self, message: Mapping[str, Any]) -> None:
        if not self.dead:
            with contextlib.suppress(RuntimeError):
                asyncio.run_coroutine_threadsafe(self._send(dict(message)), self.loop)

    async def _send(self, message: dict[str, Any]) -> None:
        with contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
            await self.out.send(SessionMessage(types.jsonrpc_message_adapter.validate_python(message)))

    async def serve(self, inbox: Any) -> None:
        async with anyio.create_task_group() as tg:
            async for item in inbox:
                data = item.message.model_dump(by_alias=True, mode="json", exclude_unset=True)
                if "method" in data and "id" in data:
                    tg.start_soon(self._answer, data)

    async def _answer(self, message: dict[str, Any]) -> None:
        method, params, rid = message["method"], message.get("params") or {}, message["id"]
        if self.dead:
            return
        if method == "initialize":
            while not self.world.gate.is_set():  # held by the test: an attempt in progress
                if self.dead:
                    return
                await anyio.sleep(0.01)
        if method == "initialize":
            result: Any = {"protocolVersion": params.get("protocolVersion"), "capabilities": {"tools": {}},
                           "serverInfo": {"name": "in-process", "version": "1"}}
        elif method == "tools/list":
            with self.world.lock:
                result = {"tools": list(self.world.tools)}
                die, self.world.die_after_listing = self.world.die_after_listing, False
            if die:
                await self._send({"jsonrpc": "2.0", "id": rid, "result": result})
                self.die()
                return
        elif method == "tools/call":
            nonce = int((params.get("arguments") or {}).get("nonce") or 0)
            with self.world.lock:
                self.world.executions[nonce] += 1
                drop, self.world.drop_next_call = self.world.drop_next_call, False
            if drop:
                self.die()
                return
            result = {"content": [{"type": "text", "text": f"ran {params.get('name')} {nonce}"}]}
        elif method == "ping":
            result = {}
        else:
            await self._send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}})
            return
        await self._send({"jsonrpc": "2.0", "id": rid, "result": result})
