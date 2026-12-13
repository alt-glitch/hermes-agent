# Plan: deps (put the tree back onto `main`'s libraries)

Lead id `deps`. Worktree `/home/dev/workspaces/_refs/wt2/deps`, branch `rw/deps`, wrapper
`/home/dev/workspaces/_refs/wt2/deps.sh`. Scratch and evidence `/home/dev/workspaces/_refs/tmp/deps/`
(`inventory.json`: every name `main` declares, its import names, the files that import it in `main` and here;
`origins.tsv`: the first `pyproject` commit naming each; `imptime-main-venv.txt`: import costs;
`scripts/`: the scripts that produced them).

The rule (operator, 2026-12-11; FRESH.md item 6): where `main` uses a library for a job, this tree uses the same
library for that job at `main`'s pin. Never hand-write a protocol, a parser of outside input, or a security
boundary. Start-up is kept by where an import sits, never by not having the library.

## Merge points

- **0. The table (this document): written 2026-12-11 14:2x UTC.** No code.
- **1+2+2b, crossed onto the main branch f1f9c6375a: `rw/deps` 3ba92a88ae** (merge this one). Full sharded run with
  `main` named (`_refs/tmp/deps/runs/full-3ba92a88ae.txt`): 93 failed, 61 errors, 4068 passed, 38 skipped (commands
  not built, live keys, TUI bundle, sandbox), 23 xfailed. The main branch's known red accounts for 64 + 28 + 15 + 4
  + 1; of the other 42, 34 fail the same on f1f9c6375a itself (`runs/questionable-base.txt`: the REPL screen
  differentials, compat homes/mcp/webhook/memory, recovery timing...), 4 passed on rerun here, and the toolsets
  algebra property and recovery-timing cases fail on f1f9c6375a too on some runs (random examples, wall-clock gaps).
  No new failure. Contents: 1. TLS trust as `main` (truststore,
  90b3790a1e; truststore at the top of `core/tls.py`, `tls` in `hermes.core.__all__`: 3ba92a88ae); 2. the gateway's
  API server and webhooks on aiohttp.web (db3276d9f5; `gateway/listener/server.py` keeps its interface, the
  hand-written HTTP/1.1 server is gone); 2b. Matrix's `formatted_body` on Python-Markdown (ef0149065c).
- 3. Provider HTTP on httpx (+ httpx-sse), Bedrock's AWS parts on botocore: **taken back** (17:25; the model lead
  had not started it and is not running). `rw/deps-model` 46b349f715 (httpx, httpx-sse; `wire/sse.py` deleted),
  then `rw/deps-bedrock` f3b51f4abf (on it: botocore's SigV4, credential chain and event-stream decoder; the
  hand-written signer, shared-file reader and frame parser deleted). **Merge `rw/deps-bedrock` f3b51f4abf** (both).
  Judges (every `test_model_*` differential/integration/property file, `main` named, + the one-shot, chat-query,
  RPC conversation and setup-to-first-reply e2e): before (3ba92a88ae, from the full run) 587 passed, 5 failed, 4
  skipped/xfailed; after 593 passed (+3 new: a `credential_process` profile signs, env keys win, no credentials is
  an auth error and never the process's keys), 2 failed, 2 skipped, 2 xfailed. The failures on both sides are
  `test_model_recovery_vs_main` cases that compare wall-clock gaps between retries with `main`'s (load ~20 here:
  different cases fail each run, 4 failed before) and one setup PTY wait that passed on rerun.
  Then 97a6beb009 (botocore at `main`'s lock version 1.43.115) and **2ecbcb91d2: truststore injected at the
  process's entry** (`cli.entry` right before the handler, `python -m hermes.rpc` at its start; the gateway already
  did), as `main`'s launcher: a library that captured the stdlib `SSLContext` before a lazy injection and builds
  one after it (urllib3 under botocore and google-auth) recursed in its setters (found by the Bedrock credential
  test). Tests: each file starts on the stdlib (`tests/conftest.py`). **Merge `rw/deps-bedrock` 2ecbcb91d2.**
  Why botocore under httpx and not `boto3.client("bedrock-runtime").converse_stream`: the request bytes are the
  model lead's wire, judged against `main`'s captured requests; what `main` got from boto3 that was hand-written
  here is the signing, the credential chain and the framing, and those now are botocore's (`main` itself signs
  its OpenAI-compatible Bedrock endpoint this way: `botocore.auth.SigV4Auth` over an httpx request).
- **6. `.env` on python-dotenv's parser: `rw/deps-core` b84606b4aa** (from `rw/deps`; core lead not running).
  `python-dotenv==1.2.4`; `EnvFile` keeps its interface (spans from each binding's original text). Judges (every
  test touching `EnvFile`/`config.env`, core config, config/status/doctor differentials with `main` named): 332
  passed, 0 failed, 13 skipped (commands not built), 1 xfailed. Start-up: +1.9 ms on the first prompt (dotenv's
  modules; logging was already loaded), none on `--version`/`--help`.
- **7. Process facts on psutil: `rw/deps-core` c4bce9725c** (on 6): `psutil==7.2.2`; ctypes sysctl/kernel32 probes
  deleted; start ticks identical to the `/proc` reading (checked). Judges (every test touching `core.proc`: leases,
  fs, exec teardown, gateway lifecycle/token lock, cron tool, pm ledger/install; differentials with `main` named):
  216 passed, 0 failed, 0 skipped. **The branch head to merge for 6+7+8: `rw/deps-core` 0665c9974b.**
- 8. Windows log rotation on concurrent-log-handler (0.9.30, portalocker 3.2.0, pywin32 311 as `main`'s lock):
  `rw/deps-core` 3b72cad20d (fills `core.log`'s opener seam on win32; not runnable on this Linux host).
  qrcode==7.4.2 in the base environment (catalog platform plugins): 0665c9974b.
- **5d. Matrix on mautrix: `rw/deps-matrix` 07668e4d73** (on 5c; helper `deps-matrix`): `mautrix==0.21.1`,
  `aiohttp-socks==0.12.0` (Linux, as `main`), python-socks at `main`'s lock version; every homeserver call through
  mautrix's `ClientAPI` (sync, send, upload, join/leave, `m.direct`, typing, receipts, redactions); the hand-written
  HTTP is gone. An aiohttp middleware keeps a 429's `retry_after_ms` (mautrix drops error bodies); media downloads
  stay size-capped as `main`'s. Judges (5 matrix files, `main` named): before 18 passed; after 18 passed, 0 failed,
  0 skipped. Start-up: `--version`, `--help`, `gateway status`, `import hermes.gateway` load no mautrix. Not done:
  inbound events still read from the sync JSON by our code, not mautrix's types and state store.
- **5e. Teams on microsoft-teams-apps: `rw/deps-teams` e783008cc2** (on 5d; helper `deps-teams`): `main`'s `[teams]`
  pin, transitive pins at `main`'s lock (msal 1.39.0, pydantic 2.14.1...); the SDK's token check (with `main`'s
  safeguards: unsigned pre-check, validation off the loop, 3 key fetches per 10 s), its handlers, `App.send`, msal
  for the bot's token; the hand-written token check and Azure AD client (`auth.py`, -187) deleted. The SDK's
  webhook route is served by the gateway's listener (FastAPI never starts); its import-time `load_dotenv` is off,
  as `main`. Judges: before 10 passed; after 10 passed, 0 failed, 0 skipped. Start-up: no SDK on `--version`,
  `--help`, `gateway status`, `import hermes.gateway`. Not done: `inbound.py` still reads the posted JSON (after the
  SDK verified it); a connector 401 no longer drops msal's cached token.
- 4. MCP on the `mcp` SDK: **moved to the tools lead** (17:10); my helper's unconverted branch `rw/deps-mcp`
  c8f9ef34fd is described for them in `plans/tools.md` "From deps ~17:10".
- croniter: the cron lead's (moved, 17:10).
- **5a. Slack on slack_sdk: `rw/deps-slack` eb0aa6add1** (contains `rw/deps` 3ba92a88ae; merge after it, or alone in
  its place). Socket Mode is slack_sdk's aiohttp `SocketModeClient`, the Web API `AsyncWebClient` (SDK retries off),
  uploads `files_upload_v2`; `slack-sdk==3.45.0` as the `slack` extra. Judges: all 16 `test_platform_slack*` (unit,
  property, integration, differential with `main` named): 16 passed, 0 failed, 0 skipped. Start-up: `--version`,
  `--help`, `import hermes.gateway` load no slack_sdk/aiohttp (probe `_refs/tmp/deps/scripts/probe.py`).
  slack-bolt not taken: row now **ask** (below).
- **5b. Discord on discord.py: `rw/deps-discord` 666f30cc0a** (contains 5a; merge after it). The hand-written
  Gateway (identify, heartbeat, resume, zombie detection, close codes) and REST rate-limit buckets are gone:
  `discord/rest.py` holds the one `discord.Client` (`Bot`), REST through its `http.request` (discord.py's buckets
  and 429 waits, `max_ratelimit_timeout` 3600 s so a 429 past an hour is a refusal, not a sleep: GD-12);
  `gateway_socket.py` reads dispatches from `socket_raw_receive`, discord.py resumes. `discord.py[voice]==2.7.1`,
  `brotlicffi==1.2.1.0`, override `pynacl>=1.6,<1.7` (all `main`'s). Judges (`test_platform_discord*`, with `main`
  named): before 19 passed; after 18 passed, 0 failed, 0 skipped (the pacing property tested the deleted bucket
  code and went with it). Stand-in changes, both what Discord sends: an interaction's `attachment_size_limit`; a
  reply's `message_reference.channel_id` in the event. Start-up: `--version`, `--help`, `import hermes.gateway`
  load no discord/aiohttp/yarl.
- **5c. Google Chat's security boundary on google-auth: `rw/deps-gchat` 11be1ff295** (on 5b; helper `deps-gchat`).
  Pushes checked by `google.oauth2.id_token.verify_oauth2_token` (cached certs `Request`, as `main`); service
  account, ADC and users' credentials as google-auth credentials; the hand-written RS256 signing and JWKS check are
  gone. Judges (`test_platform_google_chat*`, `main` named): before 18 passed; after 18 passed, 0 failed, 0 skipped.
  Start-up: `--version`, `--help`, `gateway status`, `import hermes.gateway` load no google/grpc/requests. Pub/Sub
  The whole adapter now: **merge `rw/deps-gchat` e421e6667a** (635be96451 Chat REST on google-api-python-client,
  354daab347 Pub/Sub streaming pull on google-cloud-pubsub, e421e6667a gRPC/protobuf/api-core at `main`'s lock
  versions): 18 passed, 0 failed, 0 skipped. The stand-in's Pub/Sub is a gRPC server now; a `token_url` block key
  points google-auth's user-token refresh at a stand-in. Not ported: `main`'s in-adapter backoff and Pub/Sub
  reconnect supervisor (the gateway's own retry and reconnect cover them).
- 5+. Platforms on their SDKs: brief `plans/deps-platforms.md` (slack, discord, matrix, teams, google_chat), one
  helper at a time after deps-mcp.
- 5+. Platforms with an SDK in `main`, one per slice; then the small ones.

## The table

Counts (120 names `main` declares in `dependencies`, the extras and the dependency groups):
**same 28 · restore 47 · not needed 43 · ask 2** (one verdict per name: `_refs/tmp/deps/verdicts.tsv`). "not needed (not built)" means `main`'s only users are a
feature this tree does not have yet; the library comes back in the commit that builds the feature, at `main`'s pin.
"not needed (httpx)" means `main` uses a vendor SDK only as an HTTP client for a REST call (argument under (c)).

Start-up column: where the import sits once restored. `--version`, `--help` and the first prompt must import none
of these except where noted; numbers are `python -X importtime` in `main`'s venv, min of 5, under load ~25
(`imptime-main-venv.txt`), so read them as upper bounds.

Owners: `model`, `gateway`, `platforms` (adapters other than Telegram), `tools`, `core`, `cron`, `cli`, `rpc`, `pm`,
`plugins`, `services`, `terminal`, `desktop-main`, and `deps` (this plan) for the swaps I do myself.

### `main`'s base dependencies (47)

| Library (main pin) | Job in `main` (users outside tests; why it came in) | Here today | Verdict | Owner | Start-up |
|---|---|---|---|---|---|
| truststore ==0.10.5 | TLS trust from the OS store, so a corporate root installed on the machine works (`agent/ssl_verify.py`, pm; 2f20ceb6f7 "trust the OS certificate store, one resolver") | certifi's bundle in `gateway/platforms/_web.py`, `telegram/_bot.py`; `model/client.py` default paths else certifi; `tools/net/_http.py`, `mcp/_transports.py` their own `ssl` contexts | **restore** | deps (slice 1) | lazy, at the first TLS connection (~9 ms) |
| certifi ==2026.10.19 | CA bundle path validation; transitive of httpx/requests (af5b526472) | used in 3 modules as the trust source | **same** (stays a pin; stops being the trust source) | deps | lazy |
| httpx[socks] ==0.28.1 | every HTTP client: providers, OAuth, adapters, tools, plugins (92 files; f6f75cbe2b) | 5 hand-written clients on `http.client`: `model/client.py` 291, `gateway/platforms/_web.py` 276, `tools/net/_http.py` 279, `telegram/_bot.py` 138, `tools/mcp/_transports.py` 364; 11 more modules on `urllib.request` | **restore** | deps (model client, tools/net); gateway/platforms (`_web`) | lazy, at the first request (~90 ms); on a one-shot's path to its first byte, not to the prompt |
| openai ==2.54.0 | provider calls as a client; `main` bypasses its request transform (1e39c93710, af7b60e8ec: a 12-hour GIL hang on a 1.4 MB body), turns its retries off and classifies errors itself (21d80ca683 initial) | own wires (`model/wire/*`) build the body, compared against 78 providers' fixtures | **not needed (httpx)**: see (c) | model | none |
| python-dotenv ==1.2.4 | `.env` parsing, the single owner of the grammar (`hermes_cli/dotenv_parser.py`; 0411ca1880) | `core/config/env.py` 198 lines, hand-written grammar | **restore** (parser of outside input; `core`'s "stdlib only" yields to item 6) | core | on the first-prompt path (`.env` is read at start); measure, ~20 ms worst |
| fire ==0.7.1 | argv for `batch_runner.py`, `trajectory_compressor.py`, legacy `cli.py` | none of those exist | **not needed (not built)** | — | — |
| rich ==14.3.4 | panels, tables, progress for the classic CLI and plain commands (31 files; b32cc4b09d) | hand-written ANSI in `cli/repl/*`, `services/setup/terminal.py`, `tools/toolsets/commands.py`, `pm/_commands.py` | **restore** for plain commands; the REPL's use is the terminal lead's bake-off | cli | lazy, in the commands that draw (~2-20 ms) |
| tomli-w ==1.2.0 | writes TOML for pm plugin workspaces and the relay migration | writes no TOML | **not needed (not built)** | pm | — |
| ruamel.yaml ==0.18.16 | YAML with comments kept (85383c6363) | used | **same** | core | as today |
| ruamel.yaml.clib ==0.2.15 | C parser for the above (cc5e9504c2) | used | **same** | core | as today |
| requests ==2.34.2 | a second HTTP client in plugins, speech, browser (27 files; 8d256779d8), and google-auth's transport for Google Chat (`google.auth.transport.requests`) | none | **restore** with Google Chat only, as google-auth's transport; our own HTTP calls stay on httpx (it duplicates httpx there) | platforms (google_chat) | gateway only |
| jinja2 ==3.1.6 | one optional skill script (`darwinian-evolver`) | the skill is carried unchanged | **restore** (skill content runs on it) | tools (skills) | never imported by hermes |
| firecrawl-anydoc ==0.2.4 | `read_file` on PDF, Office, EPUB, RTF to Markdown (a9e72f1b58) | `read_file` refuses these as binary (`tools/files/read.py:36`): a missing feature | **restore** with the feature | tools | lazy, inside `read_file` |
| pydantic ==2.14.1 | validation of wire contracts (`tui_gateway/contracts/*`, connectors, MCP auth; 48 files) | `rpc/_codec.py` 270 lines, a decoder compiled from annotations | **restore**: `TypeAdapter` over the same frozen dataclasses; `_tsgen` keeps walking the annotations | rpc | on the RPC server's start (TUI first prompt): measure, ~30 ms + adapters, build adapters per method lazily |
| prompt_toolkit ==3.0.53 | the classic REPL | used by `cli/repl` | **same**; goes when the terminal lead deletes the Python prompt | terminal | as today |
| croniter ==6.2.4 | cron expressions (a3ba41fce2) | `cron/_cronexpr.py` 131 lines; croniter only as a test oracle | **restore** | cron | lazy, in schedule parsing (~30 ms) |
| snowballstemmer ==3.1.1 | tool_search stemming | used | **same** | tools | as today |
| packaging ==26.3 | PEP 508 requirements and markers, PEP 440 versions for plugin and package declarations (pm, plugins; b5421f4ba6) | `pm/_project.py` evaluates PEP 508 markers by hand (~60 lines; "pm imports no packaging"); `pm/_version.py` orders upstream tool versions (not a packaging job: `main` hand-rolls that too, `pm/update.py` `version_key`) | **ask**: pm runs on the bare store interpreter before any environment exists (`pm/_boot.py`, the pm design), where packaging cannot be imported. Recommendation: as `main` (`pm/_marker_eval.py`), evaluate a marker with `packaging.markers.Marker` in the environment's Python when one exists, and keep the small evaluator only for the bare-interpreter path; plugins' requirement parsing (when built) uses packaging | pm | lazy (~7 ms) |
| defusedxml ==0.7.1 | hardened XML for `read_file`'s DOCX/XLSX parts, Windows Task Scheduler XML, skill scripts (31c8d5ff5f) | no XML read here yet; skill scripts carried | **restore** with `read_file` documents (and for the carried skill scripts) | tools | lazy |
| Markdown ==3.11.2 | Markdown to HTML for Matrix `formatted_body` and `send_message`'s HTML path (#32486; 534511bebb) | `gateway/platforms/matrix/_markdown.py` 703 + `_emphasis.py` | **restore** | platforms (matrix) | lazy, gateway only |
| PyJWT[crypto] ==2.15.1 | JWTs: Teams token check, skills hub GitHub App, A2A card signature (14e59706b7) | teams uses it (extra); Google Chat signs RS256 by hand on `cryptography` (`google_chat/_auth.py`, `_idtoken.py`) | **same** (base pin as `main`; Google Chat moves to google-auth, below) | platforms | lazy |
| urllib3 >=2.8.0 | CVE floor for requests' transitive (f6416f50fc) | — | **restore** with requests (main's floor) | platforms (google_chat) | — |
| cryptography ==50.0.2 | vault Fernet, Bitwarden | used (vault, google chat) | **same** | tools | lazy |
| aiohttp ==3.14.5 | the gateway's API server and webhooks (`aiohttp.web`, 20 gateway files), adapters' HTTP (line, mattermost, whatsapp, sms, bluebubbles, raft…), and catalog plugins that are `default: true` (weixin, qqbot) or say "aiohttp, already a Hermes dependency" | `gateway/_http.py` 156 (server) and the adapters on `_web.py` | **restore** (server: slice 2; adapters: the library `main`'s adapter used) | deps (server), platforms (adapters) | gateway only (`aiohttp.web` ~130 ms), never the CLI |
| qrcode ==7.4.2 | QR in the terminal for Telegram's managed bot; base dep for catalog plugins weixin/qqbot (4b1567f425) | none | **restore** (base, for catalog plugins) | plugins | lazy |
| tzdata ==2025.3 (win32) | IANA zones on Windows (9de893e3b0) | `zoneinfo` used, no data on Windows | **restore** (pyproject only) | deps | none |
| psutil ==7.2.2 (+ Android git pin) | pid liveness, process trees, per-OS process facts (75 files; cc38282b04: `os.kill(pid, 0)` is wrong on Windows) | `core/proc.py` 489 (ctypes `sysctl`, `kernel32`, `/proc`), `core/platform.py` | **restore** | core | lazy inside the readers (~9 ms) |
| websockets ==15.0.1 | CDP, relay, adapters, session clients | used (rpc server, discord, slack socket, buzz, mattermost) | **same** | — | as today |
| browser-harness ==0.1.13 | browser_exec engine | used | **same** | tools | as today |
| pathspec ==1.1.1 | .gitignore matching for the desktop build stamp (c2050183a5) | no build stamp | **not needed (not built)** | desktop-main | — |
| fastapi >=0.104 | the dashboard's API (82 `hermes_cli` files; 47e49da77c) | dashboard out of scope | **not needed** (dashboard out) | — | — |
| uvicorn >=0.31 | serves the dashboard and the local session WebSocket `/api/ws` (`gateway/run_api.py`) | the RPC WebSocket is served by `websockets` (a library `main` also ships) | **not needed**: the WebSocket job is done by a library already; the rest is the dashboard | — | — |
| httptools, watchfiles | uvicorn's `[standard]` parts (99049aa1f5) | — | **not needed** (2 rows; go with uvicorn) | — | — |
| python-multipart | dashboard uploads (NS-501) | — | **not needed** (dashboard out; still arrives under mcp) | — | — |
| ptyprocess >=0.7 (posix) | PTY for background processes (061fa70907) | `tools/exec/_spawn.py` on stdlib `pty` | **restore** | tools | lazy |
| pywinpty >=3.1.2 (win32) | PTY on Windows (dcba291d45) | no Windows PTY | **restore** (the only way on Windows) | tools | lazy |
| pywin32 (win32) | Windows ACLs on the home, desktop SSH runtime, log-rotation lock | none | **not needed (not built)** directly; arrives under concurrent-log-handler | core | — |
| winrt-windows-* (4 rows) | MSIX App Installer and Store update checks (7df0b56e7a, f5981cbd14) | no MSIX update path | **not needed (not built)** | services (update) | — |
| Pillow ==13.0.0 | image shrink and convert | used | **same** | agent/tools | as today |
| pillow-heif >=1.4 | HEIC/AVIF decode for vision (0a545f7fa5) | `tools/vision/_image.py:70` refuses HEIC ("install pillow-heif") | **restore** (iPhone photos regress without it) | tools | lazy |
| resvg-py ==0.5.0 | icon renderer for source desktop builds (2ce138afb2) | not built | **not needed (not built)** | desktop-main | — |
| concurrent-log-handler (win32) | cross-process log rotation on Windows (#44873; 394cdf48ce) | `core/log.py` has an `Opener` seam for it and nothing fills it: Windows rotation hits WinError 32 | **restore** | core | lazy, Windows only |
| nemo-relay | Relay telemetry runtime (0d9b7132ff) | none | **not needed (not built)** | plugins | — |

### `main`'s extras

| Library (main pin) | Extra: job in `main` | Here today | Verdict | Owner | Start-up |
|---|---|---|---|---|---|
| uvloop | `[uvloop]`: uvicorn's loop | — | **not needed** (no uvicorn) | — | — |
| anthropic ==0.125.0 | `[anthropic]`: Messages API client; retries off in `main` (1ab35ba25d) | `model/wire/anthropic.py` builds the body | **not needed (httpx)**: see (c) | model | — |
| exa-py, firecrawl-py, parallel-web (3 rows) | web search vendors' REST wrappers | `tools/web/_vendors.py`, `_firecrawl.py` over `tools/net` | **not needed (httpx)** | tools | — |
| ddgs ==9.16.0 | DuckDuckGo search | `tools/web/_ddgs.py` imports it; no extra declares it | **same**; declare `main`'s extra | tools | lazy |
| fal-client ==0.14.1 | fal image queue/upload wrapper | `tools/media/image/_fal.py` over `tools/net` | **not needed (httpx)** | tools | — |
| edge-tts ==7.3.1 | Edge TTS WebSocket client | imported lazily (`media/tts/_local.py:32`); no extra | **same**; declare the extra | tools | lazy |
| neutts, kittentts, misaki, soundfile, piper-tts (5 rows) | local TTS engines | imported lazily; no extras | **same**; declare the extras | tools | lazy |
| modal, daytona, vercel (3 rows) | sandbox SDKs | used through `backends/_base.sdk`; no extras | **same**; declare the extras | tools | lazy |
| python-telegram-bot[webhooks] ==22.8 | Telegram adapter (32 imports) | `gateway/platforms/telegram` 1124 lines on `http.client` | **restore** | gateway (Telegram is the gateway lead's) | gateway only |
| discord.py[voice] ==2.7.1 | Discord adapter, voice | `discord/` 1724 lines, own gateway socket on websockets | **restore** | platforms | gateway only |
| brotlicffi ==1.2.1.0 | aiohttp decoding Discord's Brotli attachments (bcca5ed34d) | — | **restore** with discord.py | platforms | — |
| slack-sdk ==3.45.0 | Slack Socket Mode client, Web API | `slack/` 1489 lines, own Socket Mode | **restore** (done: 5a) | platforms | gateway only |
| slack-bolt ==1.30.0 | `main`: `AsyncApp` as the event/command/action router over slack_sdk's Socket Mode client, acking each envelope when its listener returns | the adapter routes itself and acks an envelope only once the gateway admitted it (lost in between = Slack redelivers) | **ask**: Bolt's ack-on-return would undo that delivery rule; recommendation: not needed (slack_sdk does the protocol; Bolt adds only routing) | platforms | — |
| mautrix ==0.21.1 | Matrix client (1850747172) | `matrix/` 2669 lines | **restore** | platforms | gateway only |
| aiohttp-socks ==0.12.0 | Matrix through a proxy (32d4048c6b) | — | **restore** with mautrix | platforms | — |
| microsoft-teams-apps ==2.1.1 | Teams: Bot Framework activity auth and replies (5f6be7f31b) | `teams/` 689 lines, token check by hand on PyJWT | **restore** (a security boundary) | platforms | gateway only |
| aiosqlite, asyncpg (2 rows) | mautrix's E2EE crypto store (50d86b3c71) | E2EE off | **not needed (not built)** | platforms | — |
| mautrix[encryption], python-olm | `[matrix-e2ee]` | E2EE off | **not needed (not built)** (1 row: python-olm) | platforms | — |
| keyring ==25.7.0 | vault key in the OS keychain (7abb9cc0fa) | no keychain option | **not needed (not built)** | tools | — |
| elevenlabs ==1.59.0 | ElevenLabs TTS wrapper | `media/tts/_vendors.py` over HTTP | **not needed (httpx)** | tools | — |
| faster-whisper ==1.2.1, av ==18.1.0 (2 rows) | local STT; av pinned for #135245 | `media/stt/_local.py` imports faster_whisper lazily; no extra | **same**; declare the extra with the av pin | tools | lazy |
| numpy ==2.5.4 | voice and wake audio | imported lazily (`stt`) | **same** | tools | lazy |
| sounddevice ==0.5.6 | microphone and speaker for voice mode | voice mode not built | **not needed (not built)**: the terminal lead's | terminal | — |
| pyopen-wakeword, sherpa-onnx, sherpa-onnx-core, sentencepiece, pypinyin, pvporcupine (6 rows) | wake word | not built | **not needed (not built)** | terminal | — |
| pilk ==0.2.4 | WeChat SILK decode | imported lazily (`stt`) | **same**; declare `[silk]` | tools | lazy |
| google-cloud-pubsub ==2.43.0 | Google Chat's Pub/Sub pull | `google_chat/` pulls over REST by hand | **restore** | platforms | gateway only |
| firecrawl-anydoc (doc-extract) | see base | — | (base row) | | |
| python-docx, openpyxl, python-pptx, reportlab, pypdf (5 rows) | `[documents]`: the office/pdf skills' scripts | skills carried unchanged | **restore** as the extra (skill content) | tools (skills) | never imported by hermes |
| pdfplumber, pypdfium2 (2 rows) | `[documents-pdf]`: the pdf skill | skills carried | **restore** as the extra | tools (skills) | — |
| huggingface-hub | trace upload, local STT model download | not built | **not needed (not built)** | — | — |
| mcp ==2.3.0, httpx2 ==2.15.1, starlette ==1.9.0 (3 rows) | MCP client (3c252ae44b; 2.x in 11a9dcf567); starlette pinned for CVE-2026-48710 | `tools/mcp` 4541 lines, of which the protocol (`_rpc`, `_transports`, `_oauth`, `_connection`, `_calls`, `_elicit`, `_schema`) ~2,400 | **restore** | tools (MCP) | lazy, when the first MCP server connects (~550 ms in `main`'s venv: must stay off the prompt) |
| agent-client-protocol ==0.9.0 | ACP server (25481d4286) | `rpc/acp` 2007 lines, own JSON-RPC | **restore** | rpc | `hermes acp` only |
| mistralai ==2.10.1 | Voxtral STT/TTS wrapper | `media/tts/_vendors.py` over HTTP | **not needed (httpx)** | tools | — |
| opentelemetry-sdk, -exporter-otlp-proto-http (2 rows) | OTLP gateway health export | not built | **not needed (not built)** | — | — |
| boto3 ==1.43.115 | Bedrock Converse and SigV4, the full AWS credential chain (`agent/bedrock_adapter.py`) | `model/_aws.py` 214 (SigV4 by hand; refuses SSO, `credential_process`, assume-role, IMDS) and `model/wire/_eventstream.py` (AWS event stream by hand) | **restore** | deps/model (slice 3) | lazy, Bedrock only |
| google-auth ==2.62.0 | Vertex tokens; Google Chat service account; workspace skill | Google Chat signs JWT by hand; Vertex OAuth not built | **restore** (Google Chat; Vertex with the feature) | platforms, model | lazy |
| azure-identity ==1.26.0 | Entra ID tokens for Azure Foundry (9df9816dab) | not built | **not needed (not built)** | model | — |
| lark-oapi ==1.7.5 | Feishu, now a catalog plugin (ca4907dfbc) | not in core in `main` either | **not needed** (plugin's own dependency) | — | — |
| google-api-python-client, google-auth-oauthlib, google-auth-httplib2, httplib2, pyasn1 (5 rows) | `[google]`: the google-workspace skill (13038dc747; floors 64dd865912) | skill carried | **restore** as the extra | tools (skills) | — |
| youtube-transcript-api ==1.2.4 | `[youtube]`: youtube skills (#22243) | skills carried | **restore** as the extra | tools (skills) | — |

### `main`'s dependency groups

| Library | Job | Here | Verdict |
|---|---|---|---|
| pytest ==9.1.1, ruff ==0.15.22, ty ==1.1.0 (3) | tests, lint, types | same pins | **same** |
| setuptools ==84.1.0 | build | build-system pin | **same** |
| pytest-asyncio, debugpy (2) | async tests, debugging | not used | **not needed** |
| distlib (win32 test) | launcher tests on Windows | — | **not needed** |

### The other direction: what this tree depends on that `main` does not declare

| Library | Here | `main` |
|---|---|---|
| hermes-plugin-sdk (workspace) | the plugin API types | our own package |
| jsonschema ==4.26.0 | tool argument validation | imports it directly in 5 files, gets it under mcp (4.26.0 in its lock): same library |
| hypothesis, pyte (dev) | property tests, a terminal emulator for screen tests | not in `main` |
| httpx-sse ==0.4.3 (proposed, slice 3) | server-sent events from providers and MCP | in `main`'s lock under fal-client; `main` decoded SSE inside the openai/anthropic SDKs |

### (c) The vendor SDKs: why httpx, not openai and anthropic

`main` uses `openai` and `anthropic` as HTTP clients and works around everything else they do: it moves the
messages and tools into `extra_body` so the SDK's request transform never walks them (1e39c93710, af7b60e8ec: the
walk held the GIL for 12+ hours on a 1.4 MB conversation, #93650); it sets `max_retries=0` and retries in its own
loop, honoring Retry-After (1ab35ba25d); it classifies errors itself (`agent/error_classifier.py`). What is left
is transport (httpx underneath), SSE decoding, and typed response objects that `main` reads field by field.
Here, the model lead's wires build the exact request bytes and are judged against `main`'s request to 78
providers and 35 variants. So the same job is httpx (the transport the SDKs use, configured as `main` configures
it: timeouts, proxies, `[socks]`, OS trust) plus `httpx-sse` for the event stream, so no SSE parser is written by
hand. Same argument for the REST-only vendor wrappers in tools (exa, firecrawl, parallel, fal, elevenlabs,
mistral). It does not hold for SDKs that own a protocol or a security boundary: boto3 (SigV4, the credential
chain, the binary event stream), the platform SDKs, mcp, google-auth, ACP: those come back.

## Rows handed to other leads

| Rows | Lead | Note in their plan |
|---|---|---|
| provider `ssl_ca_cert`/`ssl_verify` (httpx and botocore rows taken back 17:25) | model | `plans/model.md` "From deps ~15:00", "~17:25" |
| python-telegram-bot (`platforms/telegram/`) | gateway | `plans/gateway.md` "From deps ~14:55" |
| httpx for `tools/net/_http.py`; firecrawl-anydoc + defusedxml; pillow-heif; ptyprocess, pywinpty; extras for lazily imported engines and carried skills | tools | `plans/tools.md` "From deps ~15:15" |

## Slices

Each slice: delete the hand-written module in the same commits that bring the library in; keep the package's
public interface; run that package's tests and its comparisons against `main`; measure `hermes --version`,
`--help`, bare `hermes` start-up before and after.

### Slice 1: TLS trust (truststore)

Pending.

## Progress log

- 14:2x: worktree created at 65359fdc64; table written (merge point 0).
- 14:50: slice 1 committed (90b3790a1e). Base worktree for start-up comparisons: `wt2/deps-base` (detached at
  65359fdc64); `_refs/tmp/deps/scripts/startup.sh LABEL` measures `--version`, `--help` (bench.py) and bare `hermes`
  to the `❯` prompt (pty, `first_prompt.py`) on both, alternating. `pt.sh` runs pytest with `main` named.
- 15:15: slice 3 handed to model; helper deps-mcp started on slice 4; slice 2 code written, tests running.
- 17:10 (after the fifth stop): crossed the layout conversion and merged f1f9c6375a (5a34628484; conflicts were
  imports only); full sharded run started. MCP handed to tools. Next: slack (`rw/deps-slack` 29e7651580, a commit,
  unconverted), then discord (`rw/deps-discord` e5e23a0d0c, the wip draft).

- 19:20: round closed. Done: TLS, gateway server, Matrix HTML, Slack, Discord, Google Chat (whole), Matrix client,
  Teams, provider HTTP (httpx + httpx-sse), Bedrock's AWS parts (botocore), truststore at process entry, .env
  (python-dotenv), process facts (psutil), Windows log rotation, qrcode, ACP. All in `rw/deps-all` be656ef202.
  Moved: MCP (tools), croniter (cron). Not started, written into the owners' plans: rich (cli), pydantic for the
  RPC codec (rpc), tools/net onto httpx and the tools rows (tools), python-telegram-bot (gateway), provider
  `ssl_ca_cert`/`ssl_verify` (model). Ask: packaging (pm), slack-bolt.

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From cron (2026-12-11 ~17:25 UTC): croniter restored
Row `croniter` is done on `rw/cron` bee137bb18 (with c6d66caa1c, the REASONS row): `croniter==6.2.4` moved from the
dev group to `dependencies` (uv.lock relocked offline, its dependency python-dateutil was already locked);
`cron/expression.py` (the converted `_cronexpr.py`, 130 lines) deleted; `Cron.of` validates with
`croniter(expr, 2000-01-01).get_next()` (croniter's words in the message; a never-firing expression is still refused,
REASONS row), `_cron_next` steps the naive wall time with one `croniter(expr, wall)` iterator, the DST and clock-jump
handling around it unchanged. One difference from your row: croniter is imported at the top of `cron/schedule.py`,
not inside the functions (FRESH.md "What must not come across from main": start-up by structure, not function-level
imports); `hermes.cron.schedule` is only imported by processes that read schedules (cron commands, the gateway, the
REPL's background `gateway_demand` thread). `src/` net -122 lines. `hermes cron list` on the home-a home (5 jobs): median
144 ms before, 154-172 ms after at load ~20 (croniter + dateutil import ~40 ms alone). Cron suites green with
`HERMES_MAIN` set (111 passed, 0 skipped; gateway e2e 2 of 3, the third is the main branch's `lineage_root_id` red).

## From tools (2026-12-11 ~17:40 UTC): the MCP row is taken
`rw/tools-mcpsdk` (worktree `wt2/deps-mcp`, your helper's c8f9ef34fd crossed): your rw/deps 3ba92a88ae and rw/tools
merged in; the SDK's modules live in `tools/mcp/client/` (`session`, `runtime`, `oauth`); mcp pins and main's
transitive pins re-locked. `rw/deps-mcp` is no longer used. Your other tools rows (httpx for `tools/net`, anydoc,
pillow-heif, ptyprocess, extras) are in my queue; the speech extras are with my speech helper (`rw/tools-speech`).

## From model (2026-12-11 ~17:45 UTC): slice 3, httpx part, on `rw/model-httpx` (worktree `_refs/tmp/model/wt-httpx`)
Based on `rw/model` (crossed, f1f9c6375a merged) with `rw/deps` 3ba92a88ae merged in (your `core.tls` in
`client.py`/`login/flow.py`; conflicts were imports). caca5df85a: `httpx[socks]==0.28.1`, `httpx-sse==0.4.3` in
`dependencies` (lock: httpx 0.29.0 -> 0.28.1, + httpx-sse, socksio); `client._post_events` on one `httpx.Client`
per call (`trust_env=False`, env proxy as `main` normalizes it, `core.tls.context(environ)`, Timeout connect/read
from the request); SSE through `httpx_sse.EventSource`; the cancel cut reaches the socket through httpcore's
`trace` extension (connect_tcp/start_tls), so a cancel while waiting for headers cuts too. Then `wire/sse.py`
deleted. httpx is imported inside the call only (`--version`/`--help` import none of httpx/httpcore/httpx_sse).
Not yet: route `ssl_ca_cert`/`ssl_verify` into `tls.context` (no reader on the Route yet), boto3 (Bedrock still
signs by hand in `aws_auth.py` and frames in `wire/eventstream.py`, now over httpx). Merge point to follow in
`plans/model.md`.

## From services (2026-12-11, 18:05 UTC): row `rich` partly done on rw/services
`rich==14.3.4` is in pyproject/uv.lock on rw/services (transitives at `main`'s versions), used lazily by `hermes vault`
and `hermes secrets`; the cli lead is told (`plans/cli.md`).

## From model (2026-12-11 ~18:15 UTC): your `rw/deps-model` wins; `rw/model-httpx` is withdrawn
I read your 17:25 note in `plans/model.md` only after writing caca5df85a/98f9cce277 (the same design as your
46b349f715: one client per call, the cut through httpcore's `trace`, httpx-sse, `wire/sse.py` deleted). Do not merge
`rw/model-httpx`; the row is yours. Two things from mine you may want, both small:
- `tests/integration/test_model_wires_local.py::assert_signed_as_sent` recomputes the SigV4 over every header the
  stand-in received except `authorization`, `content-length`, `accept-encoding`; httpx adds `Accept: */*` and
  `Connection` after signing, so `test_bedrock_converse_round_trip` (and the other Bedrock round trips) fail until
  `accept` and `connection` are excluded too (my diff: `git diff 4f7fce69e2 caca5df85a -- tests/integration/test_model_wires_local.py`).
- `main` normalizes the proxy value (`utils/env.normalize_proxy_url`): `socks://` -> `socks5://`, a bare
  `host:port` -> `http://host:port`. Today's `_proxy_for` parses through `Endpoint.parse`, which refuses `socks5://`
  (returns None: the proxy is silently not used). Mine returns the normalized string (`caca5df85a`, `_proxy_for`).
`rw/model` 5e73843aaf (my merge point) does not touch `client.py`, `wire/` or `pyproject.toml`; it changes
`recovery.py`, `credentials/login/nous.py` and model tests, so the two merge in either order.

- **9. `hermes acp` on agent-client-protocol: `rw/deps-acp` 19ff870e4d** (from `rw/deps`; helper `deps-acp`; rpc lead
  not running): `agent-client-protocol==0.9.0` as a base dependency (`main` ships `[acp]` in `[all]`), pydantic etc.
  at `main`'s lock; `acp.run_agent` over the protocol pipe, `verbs.Agent` is the SDK's `Agent`, updates/permission
  cards/blocks are the SDK's schema types; `jsonrpc.py` deleted. Clarify forms go out as `elicitation/create`
  through the SDK connection's private `send_request`, as `main`. Judges (ACP e2e + differential, `main` named):
  before 52 passed, 1 failed; after 55 passed (+3 new e2e), 1 failed: the same cancel test, which passes alone.
  It races the engine (a cancel in the ~600 ms before the turn starts is acknowledged but the answer still
  streams): `hermes.rpc.live`'s, not the swap's; evidence `_refs/tmp/deps-acp/cancel-race-evidence.log`.
  `scripts/parity/surfaces/acp.py` reads the Agent's methods now.

### Everything together: `rw/deps-all` a1ae96bfbf
`rw/deps-matrix` (rw/deps, slack, discord, google chat, matrix) + `rw/deps-bedrock` + `rw/deps-core`, merged with
`pyproject.toml` joined and `uv.lock` relocked at `main`'s versions; ty, ruff, boundaries clean. Full sharded run
with `main` named (`runs/full-all-a1ae96bfbf.txt`): **85 failed, 61 errors, 4078 passed, 38 skipped, 23 xfailed**
(rw/deps alone: 93 failed, 61 errors, 4068 passed). Against the rw/deps run, two new failures, neither from a swap:
`test_platform_slack_format::test_mrkdwn_is_valid_and_keeps_the_text` (hypothesis found `<# [lbl](https://t.u/v)<> `
in `slack/markup.py`, which the swap did not touch: the platforms lead's) and `test_rpc_turn_claim`
(`FlakyStrategyDefinition`, hypothesis). Then teams and ACP merged in: **`rw/deps-all` be656ef202, the one branch
to merge for everything** (lock relocked after each merge; ty, ruff, boundaries clean). On it, the teams, ACP, AWS-credential
and TLS judges: 76 passed, 0 failed, 0 skipped.

### Start-up (18:25, load ~19, 5 alternating runs, medians; `_refs/tmp/deps/scripts/first_prompt.py`, bench.py)
Bare `hermes` to the prompt: main branch f1f9c6375a 506 ms, `rw/deps-core` (dotenv + psutil) 505 ms,
`rw/deps-bedrock` (httpx, botocore) 494 ms: no change beyond noise. Import lists on the path: httpx, httpx-sse,
botocore, truststore, aiohttp and every platform SDK load on none of `--version`, `--help`, the first prompt;
python-dotenv adds 1.9 ms and psutil 8 ms to the first prompt (`core.proc` and `core.config.env` load there).
`--help`: 49 / 48 / 45 ms (7 runs). The platform SDKs load only through the registry's factory string.

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.
- (tools, ~19:00 UTC) rw/tools 193762550a: speech extras at main's pins (edge-tts 7.3.1, kittentts, piper-tts 1.8.0,
  stt-whisper = faster-whisper + av 18.1.0 (yanked upstream, main's pin), neutts). The lock resolved torch 2.15.0 where
  main's lock has 2.14.1. ElevenLabs and Mistral stay on plain HTTP (your table: "not needed (httpx)"); replays show
  the requests equal main's SDK's.

## From the overall lead (2026-12-11, 22:00 UTC): be656ef202 merging; debts recorded
Merged with the kernel round on top (landing as one stack). Raised by your branch, begun before the slop check:
`hermes.gateway` environment reads 3 -> 10 (the SDK adapters read `os.environ` directly: `discord/rest.py:159`,
`slack/api.py:69,129`, `matrix/api.py:144`, `telegram/bot_api.py:75`, `http_client.py:226`, `email/mailbox.py:41`:
the adapter is handed its environment, it does not reach for the process's), swallowing excepts 32 -> 35, unowned
background work 34 -> 36 (use `hermes.core.owner.Background`, on the main branch with this stack), ruff 14 -> 15;
`hermes.rpc` ruff 6 -> 9, background 6 -> 7, bare ids 7 -> 24 (ACP); `hermes.model` and `hermes.tools` one
environment read each; `hermes.core` one swallowing except. The gateway lead (running) takes its package's rows.
One bug from the httpx swap fixed in the merge: an empty key sent `Bearer ` with nothing after it, which h11
refuses (see `plans/model.md`).

## From product (round 2, ~21:00 UTC): the pydantic row for the RPC codec, decided by measurement
Kept hand-written for now, recorded in `contracts/intended/REASONS.md` (last row) with the numbers
(`_refs/tmp/product/codec/bench.py`, pydantic 2.14.1 in a scratch venv): import 27 ms median against the codec's
16-19; building validators for the 88 wire types 242 ms against 1.5 ms (lazily ~2.7 ms per type at first use); per
message both 1-7 µs with identical JSON; pydantic's default mode accepts `true`/`5.0`/`"5"` for a count and unknown
keys, its strict mode with extras forbidden refuses exactly what the codec refuses. The swap stays mechanical if the
operator prefers pydantic anyway. The cancel race you found is fixed (`rw/product` b2aeb8028e, `rpc/live/engine.py`
`_Stop`; property `tests/property/test_rpc_cancel_points.py`).
