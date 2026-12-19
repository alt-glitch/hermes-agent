# gateway-api: the `/api/sessions` routes of the API server

Helper of the `gateway` lead (plans/gateway.md, Run 4 item 2). Branch `rw/gateway-api` from `rw/gateway`,
worktree `_refs/wt2/gateway-api`. Files I alone write: `src/hermes/gateway/api/**`,
`tests/differential/test_gateway_api_sessions_vs_main.py`, `tests/e2e/test_gateway_api_sessions.py`, this file,
my rows in `contracts/intended/REASONS.md`.

## Restated

The API server's `/api/sessions` routes are a REST face on a profile's stored conversations, for programs that are
not our own desktop: `hermes peer dm` on another machine (list by exact title, create the "Bot Chat", run one turn
with `/chat`), external web UIs and the dashboard proxy (list, read history page by page, expand one truncated row,
rename, pin, archive, fork, delete, stream a turn), and the Browser model lock (`/model`, then every turn of that
session must run on that model or be refused). Eleven routes (`main` `gateway/platforms/api_server.py:1559-1569`):
GET/POST `/api/sessions`, GET/PATCH/DELETE `/api/sessions/{id}`, GET `/{id}/messages`, GET `/{id}/messages/{mid}`,
POST `/{id}/fork`, POST `/{id}/chat`, POST `/{id}/chat/stream`, POST `/{id}/model`.
Inputs: bearer key, path ids, query parameters, a JSON body. Outputs: `main`'s JSON envelopes (`hermes.session`,
`list`, `hermes.message`, `hermes.session.deleted`, `hermes.session.chat.completion`, `hermes.session.model_lock`)
and, for `chat/stream`, `main`'s named SSE events (`run.started`, `message.started`, `assistant.delta`, `tool.*`,
`assistant.completed`, `run.completed|failed|cancelled`, `done`). State: `state.db` (sessions, messages) of the
profile the request names (`/p/<profile>/` or the launch profile); a turn goes through the profile's rpc live
registry like every other API turn.
Must never: answer from or write into another profile's `state.db`; leak a full system prompt or `model_config`
(only `has_system_prompt`, `has_model_config`, `is_internal_child`); run a turn past the concurrency cap; let a
deleted session come back on its next inbound; run a locked session on another model silently.
Hard: (1) `main`'s session record is one `sessions` row while the rewrite's catalog answers for a lineage;
(2) `POST /api/sessions` creates an empty row, which the rewrite's store never had (a session is born with its
first message); (3) streaming a turn's events in `main`'s event names from rpc's typed events; (4) the body
grammar is loose in `main` (`message` or `input`, `id` or `session_id`, string-y booleans) and must be parsed once.

Intent, from `main`'s log: f7527b0fdb (PR #33134, "session control API — sessions/chat/fork/SSE-stream", external
UIs manage sessions over REST without the dashboard); 7cd48733db (backend-acknowledged Browser model lock);
ff763deed2 (`messages/{id}`: tool output previews on the first page, full row on demand); d66a82000c
(provider-aware routing of a session's turns).

## References read

- opencode `packages/protocol/src/groups/session.ts`: each endpoint is one row (method, path, params schema,
  payload schema, success schema, error schemas). Taken: a route table of (method, pattern) to a handler that
  receives already-parsed typed params; the fork payload "copy up to a message, omit for all". Rejected: their
  envelope (`{data: ...}`), since `main`'s envelopes are the contract.
- Datasette `datasette/views/row.py` (`_optional_json_body`, `RowUpdateView.post`): the body is parsed once,
  unknown keys are refused by name ("Invalid keys: ..."), type errors are returned as 400 before any write.
  Taken: the parse-then-act split and naming the unknown keys (`main` does the same). Rejected: errors as a list.
- Not taken from litellm's proxy: its session handling is a pass-through cache, nothing comparable.

## Design

- `hermes.gateway.api` (new subpackage; the API server moves here route family by route family): `__init__.py`
  names each module, exports `Sessions`. `api/sessions.py`: `Sessions(api)` holds one profile's `state.db`,
  catalog, streams and live registry (from that profile's `Api.runtime`, never ambient); `handle(request, path)`
  matches `(method, path parts)` to one route. Bodies are parsed once into frozen values (`Create`, `Patch`,
  `Fork`, `Chat`, `Lock`, `Route`, store's `Listing`/`MessageQuery`); refusals are `Refusal(status, message,
  code)` in `main`'s words. Turns go through `Api.start` / `Api.events` (the path chat completions use: `Send`
  into the live registry, events from `Runtime.listen`).
- Reads per `sessions` row (as `main` answers) through `hermes.store.session_rows`; writes through `catalog`
  (archive, delete, branch, model), `SessionStore` (rename with its title rules, pin, end) and `session_rows`
  (reserve, flags, lock, retire).
- An empty row reserved by `POST /api/sessions` (main's behavior) is filled by the agent at its first turn: the
  agent opens a new session over it (it is not resumed with an empty prompt).
- A turn on a session another surface owns (`source != api_server`) is refused 409 `permission_denied`, as
  `main`'s authority binding does.
- The model lock (`/model`, or `require_model_lock` on a turn) is recorded in `model_config.browser_model_lock` and
  set as the session's model (`catalog.update(model, provider)`), so every later turn opens with it.

## Edits outside my files (kept minimal)

- `src/hermes/gateway/_api.py` (+22): build `self.sessions`; one dispatch case for `/api/sessions*`; public
  `limited()` (the 429, `_limited` now uses it), `start`, `events`, `stop` (thin wrappers of `_start`, `_events`,
  the stream-closed interrupt).
- `src/hermes/store/sessions.py` (+19): `insert_session` fills a reserved empty row (`_fill_reserved`: only a row
  with no prompt hash and no messages; keeps its source, title, flags, start time) instead of failing on the id.
  Store lead: please review.
- `src/hermes/rpc/_agent.py` (+3): `_session_locked` treats a reserved empty row like a missing one (opens a new
  `Session` over it; resuming it would send an empty system prompt). Rpc lead: please review.
- `_http.py`: untouched.

## Interfaces added for others

- `hermes.store.session_rows` (new module, 427 lines): `SessionColumns`, `ModelLock`, `Listing`, `Reservation`,
  `MessageColumns`, `MessageQuery`, `MessagePage`; `read_session`, `list_sessions`, `reserve` (`SessionExists`,
  `SessionRetired`, `TitleTaken`), `is_reserved`, `retire`, `set_lock`, `set_flags`, `next_title`,
  `read_messages`, `read_message`, `encode_cursor`/`decode_cursor`. Not re-exported from `hermes.store`'s root
  (the store lead decides; `catalog` is imported the same way by rpc).

## Slices

| # | Slice | Judge | Commit |
|---|---|---|---|
| 1 | the eleven routes, the differential harness, e2e | `tests/differential/test_gateway_api_sessions_vs_main.py` (60 steps + model conversation pass, 1 strict xfail), `tests/e2e/test_gateway_api_sessions.py` (5) | 189b4ea8d3 |

## Not done

- `instructions` / `system_message` on a turn are validated but not applied: rpc's `Send` carries no per-turn
  system text (`main` appends it to that turn's system prompt). Needs `Send.instructions` through `Live`/`Job` to
  `Session.run_turn`. The differential holds it as a strict xfail.
- A per-turn `model`/`provider` without `require_model_lock` is reported in `runtime.requested` but the turn runs
  on the session's model (no per-turn model override in `Send`).
- Multimodal `message` parts: only text parts are sent; images are dropped (no attachment upload on this path).
- `author` is validated, not used (`main` labels memory with it). `X-Hermes-Session-Key` is validated and echoed,
  not used for memory scope.
- The tool preview omits `main`'s two context rules (a result kept whole when an assistant `MEDIA:` reply follows
  in its turn; the terminal delivery-command exception).
- Compression lineages: listing shows the root row (`main` projects to the tip with `_lineage_root_id`).
- The canonical "Bot Chat" (`hermes peer dm`) owner hand-off and archived-Bot-Chat resurrection are not built.
- For the gateway lead: a chat route whose session was deleted is reused by `Router.route` (`Routes.is_open` is
  None for a missing session and counts as open), so the next inbound recreates the deleted id; `main` drops the
  routes on delete (#42422).

## Progress log

- 2026-12-11: plan written; next: capture `main` (differential harness), then build.
- 2026-12-11: `main` captured (`_refs/tmp/gateway-api/captures/main.json`, `main.model.json`), routes built, the
  differential matches on every step after the three folded differences (REASONS rows "API server ..."); e2e 5/5.
  Committed 189b4ea8d3. Lines: gateway/api 778, store/session_rows 427, edits +46 (_api, store sessions, rpc _agent).

## From desktop-v1 (2026-12-19 ~15:20 UTC): the REST preview cut now follows main's turn rules too
`/api/sessions/{id}/messages?tool_preview_chars=` goes through `hermes/store/tool_preview.py` (moved from
session_rows): a delivery call's own terminal result and a plugin result whose turn's reply names media stay whole
(main e804151c38, d4a4fa996a), and envelope detection trims spaces only (42c5b3d389). Your differential 68/0.

## From scale (2026-12-19 16:55 UTC): one step of your sessions differential waits for the model's title
tests/differential/test_gateway_api_sessions_vs_main.py `get_prompted` (rw/scale 51b4097dad, 20a63ed44c): the model's
title lands after the answered turn on a thread of its own on both sides (main: agent/turn_context.py defers the
upgrade for a self-hosted route; ours: engine._title_later). Our GET used to queue behind the store's one lock and so
saw it; with state.db reads on reader connections (users' store, scale MP12) it answered "Bonjour" (the derived
title) while main answered "Fake title". `Step.settled` now asks again through tests.integration.waiting.until (30 s)
until the derived title is replaced; same comparison, the other 61 steps untouched. Lands with scale MP12.
