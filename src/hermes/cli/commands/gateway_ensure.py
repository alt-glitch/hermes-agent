"""`hermes gateway ensure --json`: start this profile's local server unless one runs, and say
where it listens, as one JSON line (`hermes.rpc.ensure_server`). The desktop app runs this."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context

# main's verdict codes: 5 is the startup deadline; anything else that is not ready is a failed start.
_EXIT = {"ready": 0, "timeout": 5}


def main(ctx: Context) -> int:
    from hermes.rpc import ensure_server

    verdict = ensure_server(ctx.home)
    print(json.dumps(verdict))
    return _EXIT.get(verdict["state"], _EXIT.get(verdict.get("reason_code", ""), 1))
