"""The Agent Client Protocol: what an editor (Zed, ...) speaks to `hermes acp` over stdio.

A thin translation over the wire's own verbs, in process: a prompt is a `turn.send` whose
session stream is followed and re-spoken as `session/update` notifications. The protocol (JSON-RPC,
its framing, the message types) is the `agent-client-protocol` SDK's, as `main` serves it; this
package is imported only by `hermes acp` (and `python -m hermes.rpc --acp`).

`connection` (one editor connection on the SDK's, over the protocol pipe), `verbs` (the SDK's `Agent`:
the ACP verbs), `turn` (one prompt: events to updates, cancel), `questions` (approvals and clarifying
questions as permission cards and forms), `sessions` (list rows, pickers, provenance, history
replay), `tool_calls` (tool-call kinds, titles and cards), `prompts` (prompt blocks to text).
"""
from hermes.rpc.acp.connection import serve

__all__ = ["serve"]
