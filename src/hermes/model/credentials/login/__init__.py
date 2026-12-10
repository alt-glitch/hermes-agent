"""Signing in: one module per provider, each with its sign-in flow and its `RefreshSpec`.

- `_flow`: the terminal a flow talks to (`Console`), HTTP, PKCE, the RFC 8628 poll, the loopback server.
- `nous`: Nous Portal device code; the shared copy other profiles import.
- `codex`: OpenAI Codex device code, and the browser login on localhost:1455.
- `anthropic`: Claude Pro/Max PKCE (paste-back code); Claude Code's and Hermes' own login files.
- `xai`: xAI Grok device code through OIDC discovery.
- `qwen`: the Qwen CLI's login file (adopted; Qwen's sign-in is discontinued).
- `minimax`: MiniMax user code with PKCE.
- `openrouter`: PKCE that yields an API key.
"""

from hermes.model.credentials.login._flow import Console, LoginFailed, transport

__all__ = ["Console", "LoginFailed", "transport"]
