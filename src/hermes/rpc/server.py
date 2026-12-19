"""The dispatcher: one implementation of every verb behind every transport.

A transport hands each received text frame to `Dispatcher.receive(connection, text)` and gives
the connection a thread-safe, ordered `send`. The dispatcher parses the JSON-RPC envelope,
parses params into the row's frozen type (`transport.codec`), runs the handler on the pool its lane names,
checks the result is the row's result type and sends the response. Events a handler emits are
sent on the same connection before its response, because both go through the connection's one
ordered queue from the handler's thread.

`hello` runs inline, before the next frame is read, so a client may pipeline calls after it.
"""

import json
import logging
import math
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NewType, Protocol

from hermes.rpc import methods
from hermes.rpc.desktop import DesktopRequests
from hermes.rpc.methods import ERROR_CODES, ErrorKind, Lane, Method
from hermes.rpc.presence import INPUT_METHODS, Presence
from hermes.rpc.transport.codec import WireError, decode, encode
from hermes.rpc.types import Epoch, SessionId

if TYPE_CHECKING:
    from hermes.model.credentials.signin import Attempt
    from hermes.rpc.handlers.dictation import Recording
    from hermes.rpc.handlers.wake import Claim
    from hermes.rpc.methods import DeviceOff
    from hermes.tools.device.descriptor import UserDevice
    from hermes.tools.media.stt.cache import LocalModels

log = logging.getLogger("hermes.rpc")

POOL_SIZES = {Lane.READ: 8, Lane.WRITE: 8, Lane.CONTROL: 4, Lane.PLUGIN: 2}


ParamPath = NewType("ParamPath", str)
"""Where a refused value sits in a request's params, as JSONPath (`$.name`, `$.create.cwd`): the error's
`data.path`. Not a file system path."""


class Fail(Exception):
    """A handler's refusal, sent as a JSON-RPC error with `data.kind`."""

    def __init__(self, kind: ErrorKind, message: str, **data: object) -> None:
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
    loopback: bool = False
    detach_screen: Callable[[], None] | None = field(default=None, repr=False)
    authenticated_socket: bool = False
    """The profile gateway accepted a token or a single-use ticket on this connection."""
    lock: threading.Lock = field(default_factory=threading.Lock)
    login: tuple[str, Attempt] | None = field(default=None, repr=False)

    local_models: LocalModels | None = field(default=None, repr=False)
    recording: Recording | None = field(default=None, repr=False)
    wake: Claim | None = field(default=None, repr=False)
    wake_lock: threading.Lock = field(default_factory=threading.Lock)

    desktop: DesktopRequests | None = field(default=None, repr=False)
    device: UserDevice | DeviceOff | None = field(default=None, repr=False)
    """The user's computer this Desktop declared (`device.declare`); None: none, or withdrawn."""
    presence: Presence = field(default_factory=Presence, repr=False)
    """When the person last gave input here (`client.activity`, and their own requests: `presence.INPUT_METHODS`)."""

    def advertise(self, methods: tuple[str, ...]) -> None:
        with self.lock:
            if self.desktop is not None:
                self.desktop.close()
                self.desktop = None
            if methods and self.authenticated_socket and self.client == "desktop" and not self.closed:
                self.desktop = DesktopRequests(self.deliver, methods)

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


type RpcId = str | int | float | None


def _number(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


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
            message = json.loads(text, parse_float=_number, parse_constant=_number)
        except ValueError, RecursionError:
            connection.send(_error(None, "parse_error", "the frame is not JSON"))
            return
        request_id = message.get("id") if isinstance(message, dict) else None
        if isinstance(request_id, bool) or not isinstance(request_id, str | int | float | None):
            connection.send(_error(None, "invalid_request", "expected a string, number or null request id"))
            return
        well_formed = isinstance(message, dict) and message.get("jsonrpc") == "2.0"
        if (well_formed and isinstance(request_id, str) and request_id.startswith("desktop:")
                and "method" not in message and ("result" in message or "error" in message)):
            if connection.desktop is not None:
                connection.desktop.answer(request_id, message)
            return
        if not well_formed or not isinstance(message.get("method"), str):
            connection.send(_error(request_id, "invalid_request", "expected a JSON-RPC 2.0 request object"))
            return
        name, params = message["method"], message.get("params", {})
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
        if name in INPUT_METHODS:
            connection.presence.input()   # the person's own hand here, answered or refused (`main`'s touch)
        self._pools[method.lane].submit(self._run, connection, request_id, method, handler, params)

    def _run(self, connection: Connection, request_id: RpcId, method: Method[Any, Any],
             handler: Handler[S, Any, Any], raw: object) -> None:
        try:
            params = decode(method.params, raw if raw is not None else {})
        except RecursionError:
            connection.send(_error(request_id, "invalid_params", "parameters nested too deeply"))
            return
        except WireError as error:
            connection.send(_error(request_id, "invalid_params", str(error), path=error.path))
            return
        try:
            self.before(method)
            result = handler(Call(connection, self.services), params)
            if not isinstance(result, method.result):
                raise TypeError(f"{method.name} returned {type(result).__name__}, not {method.result.__name__}")
            reply = json.dumps({"jsonrpc": "2.0", "id": request_id, "result": encode(result)}, ensure_ascii=False,
                               separators=(",", ":"), allow_nan=False)
        except Fail as failure:
            reply = _error(request_id, failure.kind, failure.message, **failure.data)
        except Exception as error:
            from hermes.store import HistoryMissing  # only on the failure path

            if isinstance(error, HistoryMissing):  # any method that opens such a session: its words, as a conflict
                reply = _error(request_id, "conflict", str(error))
            else:
                log.exception("%s failed", method.name)
                reply = _error(request_id, "internal", f"{method.name} failed; see the server log")
        if request_id is not None:
            connection.send(reply)

    def closed(self, connection: Connection) -> None:
        """The transport lost this connection: stop sending it events."""
        with connection.lock:
            connection.closed = True
            if connection.desktop is not None:
                connection.desktop.close()
            if connection.login is not None:
                connection.login[1].cancel()
                connection.login = None
            detach, connection.detach_screen = connection.detach_screen, None
            models, connection.local_models = connection.local_models, None
            recording = connection.recording
            connection.recording = None
        if detach is not None:
            try:
                self._pools[Lane.CONTROL].submit(detach)
            except RuntimeError:  # Already shut down.
                detach()
        if models is not None:
            models.close()
        if recording is not None:
            recording.close()
        with connection.wake_lock:
            if connection.wake is not None:
                connection.wake.close()
                connection.wake = None
        self.streams.forget(connection)

    def shutdown(self) -> None:
        for pool in self._pools.values():
            pool.shutdown(wait=False, cancel_futures=True)


def _error(request_id: RpcId, kind: ErrorKind, message: str, **data: object) -> str:
    payload: Mapping[str, object] = {"kind": kind, **data}
    return json.dumps({"jsonrpc": "2.0", "id": request_id,
                       "error": {"code": ERROR_CODES[kind], "message": message, "data": payload}},
                      ensure_ascii=False, separators=(",", ":"))
