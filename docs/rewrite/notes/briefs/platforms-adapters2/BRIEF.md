# Brief: one messaging adapter onto split-send + recorded-shape integration test

You own ONE adapter (named in your kickoff as ADAPTER). Read first:
`/home/dev/workspaces/_refs/notes/briefs/COMMON.md` (rules for every agent; note: your final message
is at most 25 lines and is read by the agent that started you; you write no report file).

## Where you work
- ONLY the git worktree `/home/dev/workspaces/_refs/wt/platforms` (branch `rw/platforms`). Several agents
  commit in it at the same time on disjoint paths. Stage and commit only your paths by name:
  `git commit -m "<type(scope): why>" -- <paths>` (for deletions: `git rm -q <path>` then include the path).
  Never `git stash`, `git reset`, `git checkout -- <path>`, `git clean`, `git add -A`, `git push`, rebase.
  If `index.lock` exists, wait a few seconds and retry. Others have staged files in the index; the
  `-- <paths>` form commits only yours.
- Paths you may touch: `plugins/platforms/ADAPTER/`, new `tests/property/split_send_rigs/ADAPTER.py`,
  new `tests/integration/platforms/test_ADAPTER.py`, new `tests/fakes/platforms/ADAPTER_standin.py`
  (if the fake server is big enough to deserve its own module), and old tests for your adapter
  (`tests/gateway/test_ADAPTER*.py`, `tests/plugins/platforms/ADAPTER/`) only to delete ones whose
  imported code is gone. Do NOT edit `gateway/platforms/*`, other adapters, `tests/property/test_platforms_*.py`,
  `tests/property/split_send_rigs/{__init__,_wire,matrix}.py`, or anything else. If the base needs a
  change, describe it in your final message instead.
- Old code (frozen, read-only): `/home/dev/workspaces/_refs/hermes-baseline`. Run `git log -S '<symbol>'`
  there before deleting anything to learn why it exists.
- Python: `/home/dev/workspaces/_refs/wt/platforms.sh .venv/bin/python -m pytest <files> -q -p no:cacheprovider`
  (cwd = worktree). Lint: `ruff check <files>` and `/home/dev/workspaces/_refs/wt/platforms.sh .venv/bin/ty check <files>`.
- Teams SDK (`microsoft_teams`) and Google (`googleapiclient`, `google.oauth2`, `google.cloud.pubsub_v1`)
  are NOT in the venv; they are in an overlay. Run with it on the path:
  `/home/dev/workspaces/_refs/wt/platforms.sh env PYTHONPATH=/home/dev/workspaces/_refs/tmp/platforms-sdk-overlay .venv/bin/python -m pytest ...`
  Integration tests that need an SDK start with `pytest.importorskip(...)`. A split-send rig must NOT
  need an overlay SDK if at all avoidable (the shared property test imports every rig); if the adapter
  imports the SDK lazily, fake the network boundary without it.

## What the base already gives you (read `gateway/platforms/base.py` around `send_part`,
`plan_text_parts`, `send_text_parts`, `_post_parts`, `_send_with_retry`; `gateway/platforms/chunking.py`;
`gateway/platforms/wait.py`; Matrix is the worked example: `plugins/platforms/matrix/adapter.py` `send`/`send_part`/`_is_transport_error`)
- `SendResult` has `parts_delivered`, `pending_parts`, `delivered_prefix`. An adapter whose text `send()` is
  "split, then post each chunk in a loop" becomes
  `async def send(self, chat_id, content, reply_to=None, metadata=None): return await self.send_text_parts(chat_id, content, reply_to, metadata)`
  plus `async def send_part(self, chat_id, text, *, reply_to, metadata, index) -> SendResult` that posts exactly
  one already-rendered part (index 0 is the first part: keep per-part rules such as reply-to only on the first
  part if that is what the adapter did). Pre/post work around the whole send (typing pause, recording the sent
  text) stays in `send` around the `send_text_parts` call. The base splits by the adapter's
  `MAX_MESSAGE_LENGTH` / `message_len_fn` / `format_message` / `truncate_message` override, stops at the first
  failed part and resumes from it on retry, so no part is posted twice.
- Set `retryable=True` on a failed part only when the request certainly never left: connection
  refused/reset/unreachable, DNS, judged by exception TYPE (e.g. `isinstance(exc, (ConnectionError, OSError)) and not isinstance(exc, TimeoutError)`,
  plus the HTTP library's connect-failure type such as `httpx.ConnectError` or `aiohttp.ClientConnectorError`),
  never by substring. A timeout is not retryable. Define the predicate locally in your adapter (the lead may
  hoist it into the base later; say so in your report).
- `gateway.platforms.wait.parse_wait(raw, cap=...)` is the one Retry-After / retry_after parser; replace any
  local parsing in your adapter.
- `gateway.platforms.helpers.split_text_fence_aware(text, limit, len_fn)` splits without `(i/n)` indicators.
  `gateway.platforms.helpers.send_chunks` is the old ad-hoc loop; do not use it (replace it where your adapter uses it).
- If the adapter already sends one message per `send()` (no split loop), leave the shape and say so; then add no rig.
  If the platform batches several bubbles in one API call (LINE push/reply up to 5 messages), keep that batching
  if it is the platform's real unit, and say what you chose.

## Steps
1. Move the text send path onto `send_part` where it is split-and-loop. Replace local retry-hint parsing with `parse_wait`.
2. Add `tests/property/split_send_rigs/ADAPTER.py` exposing `rig(wire) -> (adapter, chat_id)`: construct the real
   adapter (`PlatformConfig` with the env/config it needs; use `monkeypatch`-free construction: config extra, not
   env, where possible) and fake ONLY the network boundary (the HTTP client call or SDK method that posts one
   message) so every text post goes through `wire.post(text)` and its return value is the message id (see
   `tests/property/split_send_rigs/matrix.py` and `_wire.py`; `wire.post` raises ConnectionResetError / OSError
   (must be retryable), TimeoutError (not retryable), RuntimeError (refused)). Use a max length small enough
   that the generated texts split (matrix uses 600) if the adapter has a config knob; otherwise the texts are
   200-500 tokens and may need a longer example. Then run `tests/property/test_platforms_split_send.py`; it must pass
   with your rig included. Other agents add rigs at the same time: a failure whose falsifying example names
   another adapter is not yours (rerun; mention it). Only add a rig if the adapter now uses `send_part`.
3. Add `tests/integration/platforms/test_ADAPTER.py` (package `__init__.py` files already exist): verify the
   adapter against a recorded-shape fake at the network boundary. For HTTP platforms run a real local HTTP
   server (build on `tests/fakes/platforms/_standin.py`; `tests/fakes/platforms/telegram_standin.py` is a full example)
   implementing only the endpoints the adapter calls, shaped per the platform's published API; point the
   adapter at it through its EXISTING config/env (base URL etc.; if the adapter has no base-URL knob, say so
   and choose the least invasive seam, e.g. its HTTP client's transport/base_url, and justify it). Drive REAL
   inbound events (signed webhook POST into the adapter's own listener with a correct signature, a poll
   response, an SDK event) and assert the `MessageEvent` the adapter hands to `set_message_handler` (text, chat
   id, user, thread, media) and the outbound calls it makes (plain reply, long reply split into parts,
   reply/thread targeting, typing/reactions if the adapter has them, media send if cheap). Where old tests under
   `tests/gateway/test_ADAPTER*.py` or `tests/plugins/platforms/` carry recorded platform payloads, reuse them as
   fixtures. No mocks of our own code, no unit tests of internals: drive the public surface (connect(),
   the listener, send(), handler). Tests never write to `~/.hermes` (the wrapper sets HERMES_HOME; use tmp_path
   for any extra state).
4. Subtract in your adapter files: delete comments that narrate history or cite issue numbers as the
   explanation (keep the WHY in plain words), dead code (verify no callers with `rg` across the repo's product
   code: everything except `tests/`), flags nobody sets, `getattr(self, ...)` guards that exist only so
   `object.__new__`-built test objects survive. Keep EXACTLY: env var names, config keys, `plugin.yaml`
   contents, setup-wizard prompts, user-visible strings and locale keys, what the platform receives and sends.
5. Delete old tests for your adapter only when the code they import is gone (list them). Run the remaining old
   tests for your adapter (`tests/gateway/test_ADAPTER*.py` etc.) and fix only failures you caused that test
   behavior, not internals; an old test that pinned a removed internal may be deleted if its behavior is now
   covered by your integration test (list it and say what covers it).
6. Commit in small steps (e.g. send_part + rig; integration test; subtraction), each leaving your tests passing.

## Final message (at most 25 lines)
What changed; `wc -l` of the adapter dir's .py files before/after; whether it now uses `send_part`; the
integration test file and what it drives; anything you only read and did not exercise; any user-visible
behavior change (there should be none unless it fixes a bug: name it with evidence `path:line` or a command);
base changes you need; commits (SHA + subject); anything not done.
