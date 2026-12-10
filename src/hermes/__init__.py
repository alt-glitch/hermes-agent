"""Hermes: a personal AI agent with one core behind a CLI, a terminal UI, a desktop app and a messaging gateway.

Packages, lowest layer first. Each imports only from layers above it in this list.

- ``core``: the kernel. Home and profile identity, paths, files and locks, process identity,
  time, config, endpoints, text, redaction, logging, host facts. Standard library only.
- ``store``: SQLite stores and their typed records.
- ``model``: providers, routes, wire transports, credentials.
- ``tools``: tool specs, the pinned tool surface, tool families, execution backends, approval.
- ``agent``: the transcript, the prompt snapshot, the turn loop.
- ``cli``: the ``hermes`` command.
"""
