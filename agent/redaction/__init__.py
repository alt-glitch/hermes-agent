"""Agent-side redaction helpers over ``hermes_core.redact``; ``agent/redact.py`` is the entry point.

- ``cdp_path``: masks the session token a Chrome DevTools URL carries in its path.
- ``exact_stream``: masks registered exact secret values (vault, secret sources, the sudo
  password) in output as it streams, before any output cap can cut a value in two.
- ``url``: decides whether a URL a tool is about to open (web_extract, browser_exec) carries a key.

Import the topic module directly; this package re-exports nothing.
"""

__all__: list[str] = []
