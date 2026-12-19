# deps-mcp: `hermes.tools.mcp` on the `mcp` SDK (slice 4 of `plans/deps.md`)

Helper of the `deps` lead. Worktree `/home/dev/workspaces/_refs/wt2/deps-mcp`, branch `rw/deps-mcp` (from `rw/deps`
90b3790a1e), wrapper `/home/dev/workspaces/_refs/wt2/deps-mcp.sh`. Scratch `/home/dev/workspaces/_refs/tmp/deps-mcp/`.
Files you alone write: `src/hermes/tools/mcp/**`, `tests/*/test_tools_mcp*.py`, `tests/integration/test_compat_mcp.py`,
`tests/differential/test_tools_mcp_vs_main.py`, `formal/mcp_connection/**` (only if the table changes),
`pyproject.toml`/`uv.lock` (the mcp lines only), this file.

## The brief

Read first: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (item 6 "Dependencies", "Before a wave of work",
"Module names and package shape", "Types", "The code wins"), `COMMON.md` beside it, the last section of
`RESTART.md`, then `plans/deps.md` (the table; row `mcp`) and the `tools` lead's plan (`plans/tools.md`), whose package
this is.

The operator's rule: where `main` uses a library for a job, this tree uses the same library for that job at `main`'s
pin; never hand-write a protocol. `main`'s MCP client is the `mcp` SDK (3c252ae44b; 2.x since 11a9dcf567:
`tools/mcp/connection.py`, `transport.py`, `handlers.py`, `auth/*` in `/home/dev/workspaces/_refs/hermes-baseline`).
This tree speaks MCP by hand: `_rpc.py` (JSON-RPC sessions), `_transports.py` (stdio, Streamable HTTP, legacy SSE),
`_oauth.py` (discovery, registration, PKCE, refresh), about 870 lines plus the protocol parts of `_connection.py`,
`_calls.py`, `_elicit.py`.

Do:
1. `pyproject.toml`: `mcp==2.3.0`, `httpx2==2.15.1`, `starlette==1.9.0` (main's `[mcp]` pins; starlette for
   CVE-2026-48710) as base dependencies (main ships `[mcp]` in `[all]`, which every install gets); `uv lock`; sync as
   `mkwt.sh` does. Start-up is kept by where the import sits: the SDK (~550 ms to import) loads when the first server
   connects, never on `hermes --version`, `--help`, `import hermes.tools`, or before the first prompt.
2. Replace the protocol with the SDK, deleting the hand-written modules in the same commits (no flag, no fallback, no
   second implementation): `mcp.ClientSession` over `stdio_client` / `streamable_http_client` / `sse_client`, on one
   asyncio loop thread per hub (main runs it the same way: read `tools/mcp/runtime.py`), with elicitation and sampling
   as the SDK's callbacks feeding the existing `_elicit` behaviour, and OAuth as the SDK's `OAuthClientProvider` over a
   `TokenStorage` that reads and writes the same files (`HERMES_HOME/mcp-tokens/<name>.json`, `.client.json`,
   `.meta.json`, 0600 in 0700, `hermes_issuer`, the refresh lock: users' existing logins must keep working).
   HTTP to servers goes through httpx2 clients the SDK takes, with TLS from `hermes.core.tls.context(...)`
   (`ssl_verify`, `client_cert` as today), as `main` builds them in `tools/mcp/transport.py`.
3. Keep: the public surface (`Hub`, `Offer`, `ServerConfig`, `Settings`, `manage`, `commands`), the lifecycle table
   (`_lifecycle`, `formal/mcp_connection`), the call rules in `_calls` (re-send only when it cannot have run), `_schema`,
   `_render`, `_screen`, `_env` (the stdio child's environment is still the allowlist: pass it as the SDK's `env`), and
   TS13 (closing a stdio server ends every process it started: check what the SDK's stdio client does on close and
   what `main` adds; test it with a server that forks a grandchild).
4. New modules get plain names (no new `_name.py`: the structure rule); no `from __future__ import annotations` in a
   file you write or touch.

Judges: `tests/*/test_tools_mcp*.py`, `tests/integration/test_compat_mcp.py`, `tests/differential/test_tools_mcp_vs_main.py`
(run with `main` named: `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline` and `HERMES_BASELINE` set as
`scripts/test/shards.py --main` sets them; `/home/dev/workspaces/_refs/tmp/deps/scripts/pt.sh` shows how), the MCP stand-ins
in `tests/integration/mcp_servers`, `ty check src/hermes/tools/mcp`, `ruff check`. Before you start, run them once on
your branch and record failed/passed/skipped; after, the same counts, no new failure. Start-up: confirm with a
`sys.modules` probe that `import hermes.tools`, `hermes --version` and `hermes --help` load no `mcp`, `httpx2`, `anyio`.

Work rules (RESTART.md): commit every working unit (at least every 20 minutes), write progress below before each long
step, at most 6 processes of your own, never `git stash/reset/rebase/checkout --/clean/add -A`, stage paths by name.
Before the restatement and design, write in this file the "Before a wave of work" section (restate; read how
`main` and one or two references in `_refs/repos/` use the SDK).

Report at the end (at most 40 lines): commits; lines deleted and added; the judges before and after
(failed/passed/skipped and the skip reasons); start-up evidence; what is not done.

## Progress

(the helper writes here)

- 14:20 UTC: judges BEFORE (branch 90b3790a1e, `_refs/tmp/deps-mcp/pt.sh`, HERMES_MAIN/HERMES_BASELINE set):
  **1 failed, 62 passed, 0 skipped** (`before-judges.log`). The failure is pre-existing and not MCP's:
  `test_compat_mcp::test_mcp_list_shows_every_server_as_main_does_and_writes_nothing`: `hermes mcp list` leaves
  `backups/config/config.yaml.good.<stamp>` (the config loader's backup). No e2e MCP test exists on this branch.
  Reading main's `tools/mcp/{connection,transport,runtime}.py` and the SDK 2.3.0 client next.

## Before a wave of work (14:35 UTC)

**Restatement.** `hermes.tools.mcp` lets a user's configured MCP servers (a child on stdio, or a URL speaking
Streamable HTTP or the legacy SSE pair, optionally behind OAuth) become tools the model calls. Inputs: the
`mcp_servers.*` config, the profile's environment, the token files under `HERMES_HOME/mcp-tokens/`; outputs: tool
specs for a surface, the text a call returns, the token files (written on sign-in and refresh), and the processes it
starts. State: one connection per server, driven by the lifecycle table (`_lifecycle`, modelled in
`formal/mcp_connection`), the schema cache, the circuit breakers. It must never: replay a call that may have run
(TS15), leak a credential into a stdio child (TS12), leave a process of a closed stdio server alive (TS13), change a
conversation's `tools[]` after it was built (TS08), lose a user's sign-in (refresh under the cross-process lock,
rotated refresh tokens kept), or put the SDK (~550 ms) on the start-up path. Hard: the SDK is async (anyio) and
its contexts must be entered and left in one task, while callers are threads with deadlines and a `Cancel`; the
SDK hides HTTP statuses inside JSON-RPC errors (a 401/404/405 must still be told apart); "may it have run" must
still be answerable from SDK failures; OAuth must run non-interactively in the hub (refresh only, never a browser)
and interactively for `hermes mcp login` / `manage_connections authorize` (link handed back before the user opens it).

**References read.**
- `main` `tools/mcp/connection.py:1024-1290` (`_session_kwargs`, `_negotiate_session`: `discover()` first, legacy
  `initialize()` on any non-timeout failure, `protocol: legacy|handshake` forces initialize; `_serve_transport`:
  transport cm + `ClientSession` nested in one task, `BaseExceptionGroup` after a live session = reconnect;
  `_run_stdio`: `StdioServerParameters(env=safe_env, cwd, encoding_error_handler="replace")`, child pids snapshotted
  before/after the spawn and swept later), `transport.py:122-155` (`_build_mcp_http_client`: caller-owned httpx2
  `AsyncClient`, TLS verify object, `auth=` OAuth provider, a response hook recording 401/403 because the SDK
  folds HTTP statuses into JSON-RPC errors), `runtime.py:353-362` (one `mcp-event-loop` daemon thread running
  `loop.run_forever`, work via `run_coroutine_threadsafe`), `auth/storage.py:254-440` (`HermesTokenStorage`:
  `expires_at` on disk rebased to `expires_in` on read, `hermes_issuer` popped before validation, refresh lock
  sidecar), `auth/coordinator.py:524-560` (`_initialize` sets `token_expiry_time` from the rebased `expires_in`).
- SDK 2.3.0 in main's venv: `mcp/client/session.py` (callbacks are `async (context, params)`; capabilities are
  advertised only for callbacks given), `client/stdio.py` (new session per child; on close: stdin closed, 2 s
  grace, then `killpg` TERM/KILL **only if the leader is still alive**: a grandchild of a leader that exits on EOF
  survives, which is TS13's hole), `client/streamable_http.py:363-447` (a 4xx becomes a JSON-RPC error,
  INTERNAL_ERROR or 404 "Session terminated"; transport errors tear the task group down),
  `shared/jsonrpc_dispatcher.py:319-470` (CONNECTION_CLOSED on EOF, REQUEST_TIMEOUT, courtesy cancel on caller
  cancel), `client/auth/oauth2.py` (`TokenStorage` protocol; refresh only when the stored expiry says so; a 401
  runs the full flow, which needs `redirect_handler`/`callback_handler`).
- `_refs/repos/inspect_ai/src/inspect_ai/tool/_mcp/_local.py:140-330`: took the `AsyncExitStack` held by one owner
  task, the pagination loop that refuses a repeated cursor, and mapping the SDK's request-timeout code to
  `TimeoutError`; rejected its per-task session (we want one session per server, shared by threads).
- `_refs/repos/pydantic-ai/pydantic_ai_slim/pydantic_ai/mcp.py:1456-1560`: refcounted enter/exit around one exit
  stack; rejected (our owner is the supervisor thread and the lifecycle table, not a context manager).

**Design.** `runtime.py`: one asyncio loop on one daemon thread per hub (started at the first connect).
`client.py`: everything that touches the SDK: `open_session` (transport + `ClientSession` + negotiate + first
tool list, held by one serving task until closed), the httpx2 client factory (TLS from `hermes.core.tls`, a
response hook keeping the last HTTP status), callbacks (elicitation and sampling into `_elicit`, logging, progress,
list-changed), `Closed`/`Refused` (our classification: may it have run, which HTTP status), TS13 sweep (the child
carries `HERMES_EXEC_TAG`; after the SDK's close every tagged process left is killed). `oauth.py`: the token files
as the SDK's `TokenStorage`, a provider subclass that reads `.meta.json` and the on-disk expiry and holds
`<name>.json.refresh.lock` across a refresh, the hub's provider (no browser: a 401 parks it AUTH) and
`authorize()` (the SDK's full flow with a loopback callback; the link returned first). `_connection`,
`_calls`, `hub`, `commands`, `manage` keep their shapes and the lifecycle table; `_rpc`, `_transports`, `_oauth`
go.
- 14:50 UTC: pyproject `mcp==2.3.0`, `httpx2==2.15.1`, `starlette==1.9.0`; `uv lock` with the SDK's transitive
  pins set to main's lock (click 8.5.0, opentelemetry-api 1.45.2, pydantic 2.14.1, pydantic-core 2.50.1,
  python-multipart 0.0.32, sse-starlette 3.5.0, typing-inspection 0.4.4, uvicorn 0.54.0); synced. Writing
  `runtime.py`, `client.py`, `oauth.py` and rewiring `_connection`, `_calls`, `_elicit`, `hub`, `commands`, `manage`.
- 15:35 UTC: c8f9ef34fd: SDK swap committed (client.py, runtime.py, oauth.py; _rpc/_transports/_oauth deleted;
  in-process stand-in now yields the SDK's memory streams). `test_tools_mcp_lifecycle` 2 passed. Running the
  integration judges next (`run2.log`).
- 17:10 UTC (deps lead): the MCP row moved to the tools lead; this branch is theirs to take (note in `plans/tools.md`).

## From panels (2026-12-19 10:30 UTC): Hub.live (rw/panels 52d7d0fad1, MP9)
hermes/tools/mcp/hub.py gains one read-only accessor, `Hub.live(name) -> (ServerConfig, Discovered) | None` (the
config a LIVE connection was opened with and what it discovered; None unless live). mcp.probe uses it as main's
probe_or_live_mcp_server does: a test of a server an open conversation holds reads that connection's tools and opens
no second one (#89576), unless `refresh: true`. Nothing else in the hub changed.
