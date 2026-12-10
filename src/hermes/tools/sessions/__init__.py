"""The `session_search` tool: recall over past conversations in `state.db`, no model calls.

- `search`: `session_search(args, ctx)`, the tool: argument shapes, the profile a call reads, and
  which of the five shapes runs.
- `_discover`: discovery (one result per lineage) and search inside one session's lineage.
- `_recall`: one call over one store: lineage and live-context rules; read, scroll and browse.
- `_query`: the model's query text parsed once into terms and operators; never passed to FTS5 as syntax.
- `_db`: the read-only queries over the on-disk schema.
- `_shape`: stored rows as the model reads them: capped, slimmed, strictly redacted when recalled.
"""

__all__ = ["search"]
