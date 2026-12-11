"""The dispatcher: one implementation of every verb behind every transport.

A transport hands each received text frame to `Dispatcher.receive(connection, text)` and gives
the connection a thread-safe, ordered `send`. The dispatcher parses the JSON-RPC envelope,
parses params into the row's frozen type (`transport.codec`), runs the handler on the pool its lane names,
checks the result is the row's result type and sends the response. Events a handler emits are
sent on the same connection before its response, because both go through the connection's one
ordered queue from the handler's thread.

`hello` runs inline, before the next frame is read, so a client may pipeline calls after it.
"""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Protocol

from hermes.rpc import methods
from hermes.rpc.transport.codec import WireError, decode, encode
from hermes.rpc.methods import ERROR_CODES, ErrorKind, Lane, Method
from hermes.rpc.types import Epoch, SessionId

log = logging.getLogger("hermes.rpc")

POOL_SIZES = {Lane.READ: 8, Lane.WRITE: 8, Lane.CONTROL: 4, Lane.PLUGIN: 2}


class Fail(Exception):
    """A handler's refusal, sent as a JSON-RPC error with `data.kind`."""

    def __init__(self, kind: ErrorKind, message: str, **data: Any) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.data = data


class Streams(Protocol):
    def follow(self, key: SessionId | None, follower: Any, epoch: Epoch | None, after: int | None) -> int: ...
    def unfollow(self, key: SessionId | None, follower: Any) -> None: ...
    def forget(self, follower: Any) -> None: ...


@dataclass(eq=False)
class Connection:
    """One client. `send` must be thread-safe and keep the order of calls."""

    send: Callable[[str], None]
    client: str = ""
    ready: bool = False
    closed: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def deliver(self, text: str) -> None:
        if not self.closed:
            self.send(text)


@dataclass(frozen=True, slots=True)
class Call[S]:
    """What a handler gets besides its params."""

    connection: Connection
    services: S


type Handler[S, P, R] = Callable[[Call[S], P], R]


class Handlers[S]:
    """Handlers keyed by method row. `add` ties a function's types to its row, so the type checker
    refuses a handler whose params or result differ from the contract."""

    def __init__(self) -> None:
        self._table: dict[str, tuple[Method[Any, Any], Handler[S, Any, Any]]] = {}

    def add[P, R](self, method: Method[P, R]) -> Callable[[Handler[S, P, R]], Handler[S, P, R]]:
        def register(handler: Handler[S, P, R]) -> Handler[S, P, R]:
            if method.name in self._table:
                raise ValueError(f"{method.name} has two handlers")
            self._table[method.name] = (method, handler)
            return handler

        return register

    def get(self, name: str) -> tuple[Method[Any, Any], Handler[S, Any, Any]] | None:
        return self._table.get(name)

    def names(self) -> frozenset[str]:
        return frozenset(self._table)


class Dispatcher[S]:
    def __init__(self, handlers: Handlers[S], services: S, hello: Callable[[Connection, methods.HelloParams],
                 methods.Hello], streams: Streams,
                 before: Callable[[Method[Any, Any]], None] = lambda method: None) -> None:
        self.handlers = handlers
        self.before = before
        self.services = services
        self.hello = hello
        self.streams = streams
        self._pools = {lane: ThreadPoolExecutor(size, thread_name_prefix=f"rpc-{lane.value}")
                       for lane, size in POOL_SIZES.items()}

    def receive(self, connection: Connection, text: str) -> None:
        """Handle one frame. Never blocks on a handler; never raises."""
        try:
            message = json.loads(text)
        except ValueError:
            connection.send(_error(None, "parse_error", "the frame is not JSON"))
            return
        well_formed = isinstance(message, dict) and message.get("jsonrpc") == "2.0"
        if not well_formed or not isinstance(message.get("method"), str):
            connection.send(_error(_id(message), "invalid_request", "expected a JSON-RPC 2.0 request object"))
            return
        request_id, name, params = message.get("id"), message["method"], message.get("params", {})
        if name == methods.HELLO.name:
            self._run(connection, request_id, methods.HELLO, lambda call, p: self.hello(call.connection, p), params)
            return
        entry = self.handlers.get(name)
        if entry is None:
            connection.send(_error(request_id, "method_not_found", f"no method {name!r}"))
            return
        if not connection.ready:
            connection.send(_error(request_id, "protocol", "call hello first"))
            return
        method, handler = entry
        self._pools[method.lane].submit(self._run, connection, request_id, method, handler, params)

    def _run(self, connection: Connection, request_id: Any, method: Method[Any, Any],
             handler: Handler[S, Any, Any], raw: Any) -> None:
        try:
            params = decode(method.params, raw if raw is not None else {})
        except WireError as error:
            connection.send(_error(request_id, "invalid_params", str(error), path=error.path))
            return
        try:
            self.before(method)
            result = handler(Call(connection, self.services), params)
            if not isinstance(result, method.result):
                raise TypeError(f"{method.name} returned {type(result).__name__}, not {method.result.__name__}")
            reply = json.dumps({"jsonrpc": "2.0", "id": request_id, "result": encode(result)}, ensure_ascii=False,
                               separators=(",", ":"))
        except Fail as failure:
            reply = _error(request_id, failure.kind, failure.message, **failure.data)
        except Exception:
            log.exception("%s failed", method.name)
            reply = _error(request_id, "internal", f"{method.name} failed; see the server log")
        if request_id is not None:
            connection.send(reply)

    def closed(self, connection: Connection) -> None:
        """The transport lost this connection: stop sending it events."""
        connection.closed = True
        self.streams.forget(connection)

    def shutdown(self) -> None:
        for pool in self._pools.values():
            pool.shutdown(wait=False, cancel_futures=True)


def _id(message: Any) -> Any:
    return message.get("id") if isinstance(message, dict) else None


def _error(request_id: Any, kind: ErrorKind, message: str, **data: Any) -> str:
    payload: Mapping[str, Any] = {"kind": kind, **data}
    return json.dumps({"jsonrpc": "2.0", "id": request_id,
                       "error": {"code": ERROR_CODES[kind], "message": message, "data": payload}},
                      ensure_ascii=False, separators=(",", ":"))
