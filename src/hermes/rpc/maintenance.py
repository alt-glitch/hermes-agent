"""Profile-owner maintenance for the CLI. A lost response must never retry as a local write."""

import json
import time
from collections.abc import Callable
from pathlib import Path

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from hermes.core.home import Home
from hermes.rpc import methods as m
from hermes.rpc.live.busy import SessionLeases
from hermes.rpc.transport import codec, daemon
from hermes.rpc.types import SessionId
from hermes.store import retention
from hermes.store.session_dump import SessionMatch


class OwnerFailure(Exception):
    """The gateway did not confirm whether the operation committed."""


def busy_checker(home: Home) -> Callable[[str], bool]:
    leases = SessionLeases(home.path)
    return lambda sid: leases.held(SessionId(sid))


def prune(home: Home, filters: SessionMatch, policy: retention.Prune | retention.NeverActive,
          reviewed: str) -> m.Pruned:
    address = daemon.attach(home, start=False)
    if address["state"] != "ready":
        raise OwnerFailure("The gateway is not available for this profile.")
    params = m.PruneSessions(
        filters=filters, reviewed=reviewed,
        include_archived=isinstance(policy, retention.Prune) and policy.include_archived,
        include_pinned=isinstance(policy, retention.Prune) and policy.include_pinned,
        never_active_before=policy.before if isinstance(policy, retention.NeverActive) else None)
    try:
        with connect(address["url"], subprotocols=address["protocols"], proxy=None, open_timeout=5) as ws:
            def invoke[P, T](number: int, method: m.Method[P, T], args: P) -> T:
                ws.send(json.dumps({"jsonrpc": "2.0", "id": number, "method": method.name,
                                    "params": codec.encode(args)}))
                until = time.monotonic() + 180
                while True:
                    reply = json.loads(ws.recv(timeout=max(0.0, until - time.monotonic())))
                    if not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0":
                        raise OwnerFailure("Invalid gateway response.")
                    if reply.get("method") == "event":
                        continue
                    if reply.get("id") != number or "result" not in reply or "error" in reply:
                        raise OwnerFailure("The gateway refused this request.")
                    return codec.decode(method.result, reply["result"])

            hello = invoke(1, m.HELLO, m.HelloParams(client="cli", protocol=m.PROTOCOL))
            if (hello.profile != home.profile.name or hello.protocol != m.PROTOCOL
                    or Path(hello.home).resolve() != home.path.resolve()):
                raise OwnerFailure("The gateway is serving a different profile.")
            return invoke(2, m.SESSION_PRUNE, params)
    except (WebSocketException, OSError, ValueError) as error:
        raise OwnerFailure("The connection to the gateway failed.") from error
