"""The `hermes` commands this package answers; the cli table's rows name these as `handler=`.

- `gateway_ensure`: `hermes [-p P] gateway ensure [--json] [--timeout S]`: start the profile's
  backend unless it runs; print one credential-free JSON verdict (`transport.daemon`).
- `gateway_attach`: `hermes [-p P] gateway attach [--json] [--start|--recover] [--timeout S]`: the
  verdict plus one single-use ticket and the subprotocols to dial `url` with. The desktop app runs
  `attach --start --json` once per connect.

Exit codes as `main`'s: 0 ready, 2 invalid invocation, 5 deadline, 7 inaccessible.
"""
from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from hermes.core.home import Home

INVALID = {"state": "inaccessible", "reason_code": "invalid_invocation", "endpoint": None}


class Invocation(Protocol):
    """What a handler reads of the cli's context."""

    @property
    def home(self) -> Home: ...

    @property
    def args(self) -> Any: ...


def gateway_ensure(ctx: Invocation) -> int:
    from hermes.rpc.transport.daemon import EXIT_CODES, ensure

    timeout = _timeout(ctx.args)
    if timeout is None:
        return _emit(INVALID, 2)
    verdict = ensure(ctx.home, timeout)
    return _emit(verdict, EXIT_CODES[verdict["state"]])


def gateway_attach(ctx: Invocation) -> int:
    from hermes.rpc.transport.daemon import EXIT_CODES, attach

    timeout = _timeout(ctx.args)
    if timeout is None:
        return _emit(INVALID, 2)
    start = bool(getattr(ctx.args, "start", False) or getattr(ctx.args, "recover", False))
    verdict = attach(ctx.home, start=start, timeout=timeout)
    return _emit(verdict, EXIT_CODES[verdict["state"]])


def _timeout(args: Any) -> float | None:
    try:
        value = float(getattr(args, "timeout", "60"))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _emit(payload: dict[str, Any], code: int) -> int:
    print(json.dumps(payload, separators=(",", ":"), sort_keys=True), flush=True)
    return code
