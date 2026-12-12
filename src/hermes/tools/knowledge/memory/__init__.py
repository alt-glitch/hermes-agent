"""The `memory` tool: curated notes in `memories/MEMORY.md` and the user profile in `USER.md`.

Both files are entries joined by a line holding only `§`. The system prompt shows them as they
were when the session started; writes here reach the disk at once and the prompt next session.

- `handler`: `memory(args, ctx)`, the tool: argument shapes, the target and config gates, the
  locked read-change-write and the per-turn cap on failed consolidations.
- `edits`: each operation as a pure function of the current entries and the char limit.
- `store_file`: reading, writing and snapshotting a store file.
"""

__all__ = ["approval", "handler"]
