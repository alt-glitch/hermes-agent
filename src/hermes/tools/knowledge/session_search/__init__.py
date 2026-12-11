"""The `session_search` tool: recall over past conversations in `state.db`, no model calls.

- `search`: `session_search(args, ctx)`, the tool: argument shapes, the profile a call reads, and
  which of the five shapes runs.
- `discovery`: discovery (one result per lineage) and search inside one session's lineage.
- `recall`: one call over one store: lineage and live-context rules; read, scroll and browse.
- `query`: the model's query text parsed once into terms and operators; never passed to FTS5 as syntax.
- `state_db`: the read-only queries over the on-disk schema.
- `shaping`: stored rows as the model reads them: capped, slimmed, strictly redacted when recalled.
"""

__all__ = ["search"]
