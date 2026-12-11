"""The Agent Client Protocol: what an editor (Zed, ...) speaks to `hermes acp` over stdio.

A thin translation over the wire's own verbs, in process: a prompt is a `turn.send` whose
session stream is followed and re-spoken as `session/update` notifications. JSON-RPC is spoken
with the standard library.

`connection` (one editor connection), `jsonrpc` (JSON-RPC both ways over a byte stream), `verbs` (the
ACP verbs), `turn` (one prompt: events to updates, cancel), `questions` (approvals and clarifying
questions as permission cards and forms), `sessions` (list rows, pickers, provenance, history
replay), `tool_calls` (tool-call kinds, titles and cards), `prompts` (prompt blocks to text).
"""
from hermes.rpc.acp.connection import serve

__all__ = ["serve"]
