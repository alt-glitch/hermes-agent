Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a helper of the `product` lead (plan `/home/dev/workspaces/_refs/notes/plans/product.md`). One slice, narrow.

Goal: the gateway's `/api/sessions` is red on the main branch: 64 tests (3 failed in `tests/e2e/test_gateway_api_sessions.py`,
61 errors in `tests/differential/test_gateway_api_sessions_vs_main.py`, list in
`/home/dev/workspaces/_refs/tmp/product/sessions-before.txt`). Cause: `src/hermes/store/session_rows.py` reads the
columns `sessions.lineage_root_id` and `sessions.lineage_activity_at`, which the kernel lead removed (commit be5bfdc4f6:
lineage is computed by query in `src/hermes/store/lineage.py`; a fresh `state.db` no longer has the columns). Make
all 64 green by computing lineage through `hermes.store.lineage` (its rule is the only rule: `root_of`, `members`,
`WALK`, `listed_root`, `CHAIN_ACTIVITY`, `freshest`; `src/hermes/store/catalog.py` shows how a listing embeds them).
Every use: `list_sessions` (root filter and the order by the lineage's freshest activity), `file_in_inbox`
(marks every member unread), `_lineage` (root and tip), `read_messages` and `read_message` (members). Nothing may
read those two columns again (`rg lineage_root_id src` empty).

While you are in that file, the type ratchet (`scripts/lint/py_types.py --check`) is red for it (rows listed in
`/home/dev/workspaces/_refs/notes/plans/core.md`, last section "From model"): type the values, never raise the
baseline: session ids as `hermes.core.ids.SessionId`, times as `hermes.core.units.EpochSeconds`, and the
"optional bag" dataclasses only where a union is the honest shape (if a field is optional in `main`'s JSON, leave
it). Update the callers in `src/hermes/gateway/api/sessions.py`, `src/hermes/gateway/bots/`, `src/hermes/rpc/live/engine.py`
as the types need (parse the id once where it enters: the route's path).

Do not redesign the module: the product lead is building the session query service that will replace its listing
next; your job is green tests on the existing shape, at `main`'s answers.

Setup: `/home/dev/workspaces/_refs/mkwt.sh product-rows` (worktree `/home/dev/workspaces/_refs/wt2/product-rows`,
branch `rw/product-rows`). Run the two files with `main` named, e.g. a copy of
`/home/dev/workspaces/_refs/tmp/product/t.sh` with the worktree path changed (`-q <files>`). Then also run
`tests/integration` files that import `session_rows` or the gateway API (rg for them), `ruff check`, `ty check` on
the touched files, `scripts/lint/py_types.py --check` and `scripts/lint/boundaries.py` if present. Rules: FRESH.md
(`/home/dev/workspaces/_refs/notes/briefs/FRESH.md`, "Types" and "The code wins"); no `from __future__ import
annotations`; no sleeps in tests; stage files by name; never stash, reset, rebase, clean or `add -A`; never push.
Commit as soon as the 64 are green (message `fix(store): /api/sessions reads lineage by query (64 red tests green)`),
then the typing as a second commit. Report: commit ids, the before/after counts (failed, passed, skipped with
reasons), anything you found that the product lead must know. Keep it under 25 lines.
