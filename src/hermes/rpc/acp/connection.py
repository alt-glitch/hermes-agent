"""One editor connection, from its first frame to its hang-up."""
from __future__ import annotations

from typing import TYPE_CHECKING, BinaryIO

from hermes.rpc.acp.verbs import Agent, LazyApp
from hermes.rpc.acp.jsonrpc import Peer

if TYPE_CHECKING:
    from hermes.core.home import Home


def serve(home: Home, reader: BinaryIO, writer: BinaryIO) -> int:
    """Serve the Agent Client Protocol for *home*'s profile on *reader* and *writer* until the
    editor closes its end. Turns its prompts started are stopped; the exit status is 0."""
    app = LazyApp(home)
    peer = Peer(writer)
    agent = Agent(home, peer, app)
    try:
        peer.serve(reader, agent.on_request, agent.on_notification)
    finally:
        peer.hang_up()
        agent.close()
        peer.close()
        app.close()
    return 0
