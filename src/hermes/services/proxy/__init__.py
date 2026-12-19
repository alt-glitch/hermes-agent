"""`hermes proxy`: a local OpenAI-compatible server that forwards to a provider the user is signed in to,
with the user's own credential (`upstream`: Nous Portal, xAI Grok OAuth; `server`: the forwarding)."""

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ = ["server", "upstream"]
