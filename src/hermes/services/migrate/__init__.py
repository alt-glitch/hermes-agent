"""`hermes migrate`: moving a user over from another agent, and rewriting retired settings.

- ``agents``: the six agents `main` offers to import from (OpenClaw, Claude Code, Codex CLI, Cursor, Grok Bot,
  OpenBot), found on this computer, imported by the `agent-importers` catalog plugin's `hermes import-agent`.
- ``xai``: config slots that name an xAI model retired on May 15, 2026, and their replacements.
- ``relay``: the legacy NeMo Relay exporter variables in `.env`, turned into `relay-plugins.toml`.
"""

__all__ = ["agents", "relay", "xai"]
