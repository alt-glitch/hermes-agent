"""`python -m hermes.rpc --stdio | --ws HOST:PORT | --acp [-p PROFILE]`: serve one profile.

`--stdio` speaks the wire on stdin/stdout (a child-process client such as the terminal UI).
`--ws` listens on a WebSocket and prints one ready line on stdout:
`{"url": "ws://127.0.0.1:PORT/", "token": "...", "subprotocol": "hermes.wire.v1"}`. The token is
`HERMES_RPC_TOKEN` when set (a supervisor that chose one), else random. `--acp` serves the Agent
Client Protocol to an editor on stdio.
"""

import argparse
import json
import logging
import os
import secrets
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.home import Home


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hermes.rpc", description="Serve Hermes to a client.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stdio", action="store_true", help="JSON-RPC on stdin/stdout")
    mode.add_argument("--ws", metavar="HOST:PORT", help="JSON-RPC on a WebSocket (port 0 picks one)")
    mode.add_argument("--acp", action="store_true", help="Agent Client Protocol on stdin/stdout")
    mode.add_argument("--ensure", action="store_true",
                      help="start the profile's WebSocket server unless it runs; print where (JSON)")
    parser.add_argument("--record", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("-p", "--profile", help="serve this profile instead of the active one")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(asctime)s %(name)s %(message)s")

    from hermes.core import tls

    tls.install()  # the OS trust store under every context, before any client library is imported (as main)
    from hermes.core.home import resolve, set_process_home

    home = resolve(os.environ, args.profile)
    set_process_home(home)
    # The home's layout and its SOUL.md, as `main`'s first config load gives every server it starts
    # (hermes_cli/config.py ensure_hermes_home -> _ensure_default_soul_md) and this tree's CLI gives its own.
    from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
    from hermes.core.home import initialize

    initialize(home.path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    if args.ensure:
        from hermes.rpc.commands import gateway_ensure

        return gateway_ensure(argparse.Namespace(home=home, args=argparse.Namespace(timeout="60")))
    if args.stdio or args.acp:
        from hermes.rpc.transport import stdio

        protocol = stdio.claim_stdout()
        if args.acp:
            from hermes.rpc.acp import serve

            return serve(home, sys.stdin.buffer, protocol)
        from hermes.rpc.assembly import start

        app = start(home)
        try:
            return stdio.serve(app.dispatcher, sys.stdin.buffer, protocol)
        finally:
            app.close()
    return _serve_ws(home, args.ws, args.record)


def _serve_ws(home: Home, address: str, record: bool) -> int:
    import asyncio

    from hermes.rpc.assembly import start
    from hermes.rpc.transport import daemon, websocket

    host, _, port = address.rpartition(":")
    app = start(home)
    token = os.environ.get("HERMES_RPC_TOKEN") or secrets.token_urlsafe(24)

    def ready(line: str) -> None:
        websocket.announce(line)
        if record:
            daemon.record(home, json.loads(line)["url"], token)

    try:
        asyncio.run(websocket.run(app.dispatcher, host or "127.0.0.1", int(port), token, ready))
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
