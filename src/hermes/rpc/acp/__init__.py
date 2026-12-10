"""The Agent Client Protocol: what an editor (Zed, ...) speaks to `hermes acp` over stdio.

A thin translation over the wire's own verbs, in process: a prompt is a `turn.send` whose
session stream is followed and re-spoken as `session/update` notifications. JSON-RPC is spoken
with the standard library.

`_serve` (one editor connection), `_peer` (JSON-RPC both ways over a byte stream), `_agent` (the
ACP verbs), `_turn` (one prompt: events to updates, cancel), `_ask` (approvals and clarifying
questions as permission cards and forms), `_session` (list rows, pickers, provenance, history
replay), `_tools` (tool-call kinds, titles and cards), `_content` (prompt blocks to text).
"""
from hermes.rpc.acp._serve import serve

__all__ = ["serve"]
