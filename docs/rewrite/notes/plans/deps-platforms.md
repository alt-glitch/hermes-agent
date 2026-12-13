# deps-platforms: chat platforms onto the SDKs `main` uses (slice 5+ of `plans/deps.md`)

Helper(s) of the `deps` lead, one platform per helper run, one helper at a time. Each run gets a worktree
`/home/dev/workspaces/_refs/wt2/deps-<platform>` on branch `rw/deps-<platform>` from `rw/deps`, wrapper
`/home/dev/workspaces/_refs/wt2/deps-<platform>.sh`, scratch `/home/dev/workspaces/_refs/tmp/deps-<platform>/`.
Files you alone write: `src/hermes/gateway/platforms/<platform>/**` (or `<platform>.py`), its tests
(`tests/*/test_platform_<platform>*.py`, `tests/integration/<platform>_standin.py`), `pyproject.toml`/`uv.lock`
(your extra's lines only), your section of this file.

## The brief (every platform)

Read first: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (item 6 "Dependencies", "Before a wave of work",
"Module names and package shape", "Types", "The code wins"), `COMMON.md` beside it, the last section of `RESTART.md`,
`plans/deps.md` (the table), and `plans/platforms.md` (the adapters' lead, whose package this is; its spec of `main`
for your platform is `_refs/tmp/platforms/spec/<platform>.md` when present).

The operator's rule: where `main` uses a library for a job, this tree uses the same library for that job at `main`'s
pin; never hand-write a protocol, a parser of outside input, or a security boundary. `main`'s adapter for your
platform (`/home/dev/workspaces/_refs/hermes-baseline/plugins/platforms/<platform>/`, read-only) speaks the platform
through its SDK; ours speaks it by hand over `gateway/platforms/_web.py` (`http.client`) and `websockets`.

Do:
1. Add `main`'s pins as an extra named as `main` names it (see the table below), `uv lock`, sync as `mkwt.sh` does.
2. Rewrite the adapter's transport on the SDK: the connection (gateway socket, Socket Mode, sync loop, webhook auth),
   the REST calls, the rate limits and retries the SDK owns. Delete the hand-written protocol modules in the same
   commits (no flag, no fallback, no second implementation). Keep the adapter's behavior and the `Adapter` interface
   (`hermes.gateway.adapter`), what the user sees on the platform (message text, chunking, threads, reactions,
   files), its config keys, its access rules, and the `SendResult` semantics (`NotSent` = safe to retry, a write whose
   fate is unknown = `unknown`). Read `main`'s adapter for how it drives the SDK (intents, event handlers, the client
   options it sets and why: `git log` on those lines). The SDK is imported only when the platform is configured
   (start-up: `hermes --version`, `--help`, the first prompt, and `hermes gateway status` load none of it).
3. The stand-in (`tests/integration/<platform>_standin.py`) is the judge's server: point the SDK at it the way the
   SDK allows (a base URL option, a custom HTTP session, the gateway URL the stand-in's REST answers with); change
   the stand-in only where the SDK legitimately speaks differently from the hand-written client (headers, call
   order), never to make a wrong request pass. Keep every scenario the tests cover.
4. New modules get plain names (no new `_name.py`); no `from __future__ import annotations` in a file you write.

Judges: `tests/*/test_platform_<platform>*.py` (with `main` named: `HERMES_MAIN` and `HERMES_BASELINE` as
`scripts/test/shards.py --main` sets them; `/home/dev/workspaces/_refs/tmp/deps/scripts/pt.sh` shows how), `ty check`
and `ruff check` on the package. Run them once before you change anything and record failed/passed/skipped; after,
the same, with no new failure. Start-up: a `sys.modules` probe that `import hermes.gateway`, `hermes --version` and
`hermes --help` load none of the SDK.

Work rules (RESTART.md): commit every working unit (at least every 20 minutes) on your branch, staging paths by name;
write progress in your section below before each long step; at most 6 processes of your own; never `git
stash/reset/rebase/checkout --/clean/add -A`; never push. Report at the end (at most 40 lines): commits; lines deleted
and added; judges before/after (failed/passed/skipped, skip reasons); start-up evidence; what is not done.

## Platforms, in order

| Platform | `main`'s SDK and pins (extra) | Ours (to replace) | Notes |
|---|---|---|---|
| slack | `slack-bolt==1.30.0`, `slack-sdk==3.45.0`, `aiohttp==3.14.5` (`[slack]`) | `slack/` 1489 lines: own Socket Mode on websockets, Web API on `_web` | `main`: `AsyncApp` + `AsyncSocketModeHandler`, `AsyncWebClient` |
| discord | `discord.py[voice]==2.7.1`, `brotlicffi==1.2.1.0` (`[discord]`; `main` overrides `pynacl>=1.6,<1.7`) | `discord/` 1724 lines: own gateway socket (identify, heartbeat, resume), REST on `_web` | voice is not built here: no voice code, but keep `main`'s extra |
| matrix | `mautrix==0.21.1`, `aiohttp-socks==0.12.0` (`[matrix]`, Linux in `main`) | `matrix/` (sync loop, client-server API on `_web`) | E2EE stays off (no `[matrix-e2ee]`) |
| teams | `microsoft-teams-apps==2.1.1` (`[teams]`) | `teams/` 689 lines (connector REST, token acquisition) | `main` checks the inbound JWT with PyJWT itself (adapter.py:181-262): that part is the same library already |
| google_chat | `google-cloud-pubsub==2.43.0`, `google-api-python-client`, `google-auth`, `google-auth-httplib2`, `httplib2` (`[google-chat]` + `[google]` pins) | `google_chat/` 1291 lines: RS256 assertion and ID-token checks by hand, Pub/Sub and Chat over REST | the ID-token check (`google.oauth2.id_token.verify_oauth2_token`) and the service-account/ADC credentials are the security boundary: first |

## Progress

(each helper writes a section here: `### <platform>`)

### slack (deps lead, 17:20)
`rw/deps-slack` eb0aa6add1 (crossed onto the main branch): slack_sdk Socket Mode + `AsyncWebClient`; 16/16 judges pass.

### discord (deps lead, 17:35)
`rw/deps-discord` 666f30cc0a (on eb0aa6add1): discord.py; 18 passed, 0 failed, 0 skipped (before 19; one property of
the deleted bucket code removed). Next in this file's order: matrix (mautrix), teams, google_chat.

### google_chat (helper `deps-gchat`, started 17:45)
Worktree `/home/dev/workspaces/_refs/wt2/deps-gchat`, branch `rw/deps-gchat` from `rw/deps-discord` 666f30cc0a (already
across the layout conversion: module names have no underscore; new modules get plain names), wrapper
`/home/dev/workspaces/_refs/wt2/deps-gchat.sh`, scratch `/home/dev/workspaces/_refs/tmp/deps-gchat/`. Files you alone write:
`src/hermes/gateway/platforms/google_chat/**`, `tests/*/test_platform_google_chat*.py`, the google chat stand-in, the
`google-chat` extra's lines in `pyproject.toml` and `uv.lock`, this section.
Order: (1) the security boundary: the inbound ID-token check (`id_token.py`, `main`:
`google.oauth2.id_token.verify_oauth2_token` with a cached `google.auth.transport.requests.Request`, adapter.py:93-110,
913) and the service-account / ADC credentials and token minting (`auth.py`, `main`: `google.oauth2.service_account`,
`google.auth.default()`), deleting the hand-written RS256 signing and JWKS checks; commit and record a merge point.
(2) Then Pub/Sub pull on `google-cloud-pubsub` and the Chat REST calls on `google-api-python-client` as `main` drives
them (sync clients in `asyncio.to_thread`), if the judges allow it this round; else stop after (1) and say so.
Pins: `main`'s (`google-cloud-pubsub==2.43.0`, `google-api-python-client`, `google-auth==2.62.0`, `google-auth-httplib2`,
`httplib2`, `requests` and `urllib3>=2.8.0` as `main` pins them; read `main`'s pyproject extras `[google-chat]`/`[google]`).
Imports: the library is imported at the top of the module that uses it; that module is reached only through the
platform registry's factory string (`hermes.gateway.platforms.google_chat:create`), never imported inside a
function (an `audit` lead is adding a ratchet for that). Tokens are `hermes.core.secret.Secret` (`.reveal()` at the
library boundary). TLS: the gateway process installs truststore (`hermes.core.tls.install()`), so libraries' default
contexts already trust the OS store; requests-based google-auth transports go through it too.
Progress (deps-gchat): judges-before running (log `tmp/deps-gchat/judges-before.log`; ty and ruff on the
package clean). Plan for (1): `google-chat` extra = `main`'s pubsub pin + the `[google]` pins the adapter needs
(google-api-python-client, google-auth, google-auth-httplib2, httplib2, pyasn1) + requests/urllib3 at `main`'s pins;
`id_token.Verifier` on `verify_oauth2_token` in a thread with `main`'s 5-minute GET-caching `Request` (the stand-in's
`certs_url` reached by that transport mapping Google's certs URL); `auth.Tokens` on google-auth credentials
(`service_account.Credentials.from_service_account_info`, `google.auth.default`), `UserTokens` on
`google.oauth2.credentials.Credentials` (refresh + write back owner-only, as `main`'s oauth.py).
(17:2x UTC) judges before: 18 passed, 0 failed, 0 skipped (`-rs`: none); ty and ruff clean. Step (1) written (extra + lock,
`id_token.py` on `verify_oauth2_token`, `auth.py` on google-auth credentials, stand-in's assertion `aud` now Google's
token endpoint as google-auth sends it); judges-1 running. Start-up probe (extended watch list in
`tmp/deps/scripts/probe.py`): `--version`, `--help`, `gateway status`, `import hermes.gateway`: no google/grpc/requests.
(17:3x UTC) step (1) green, MERGE POINT `rw/deps-gchat` 11be1ff295: judges 18 passed, 0 failed, 0 skipped; ty, ruff clean.
Next: step (2), Chat REST on googleapiclient (stand-in is REST already), then Pub/Sub on google-cloud-pubsub
(streaming pull is gRPC: the stand-in's Pub/Sub would become a grpcio server).
(17:43 UTC) step (2a) written: Chat REST on google-api-python-client (`chat.py`: one discovery client from the bundled
document, root moved for the stand-in since `api_endpoint` keeps uploads on https; per-call `AuthorizedHttp`, as
`main`; media download via `MediaIoBaseDownload`, downloadUri via `AuthorizedSession`); stand-in parses the
upload's multipart with `email.parser` (the library writes LF line ends). Judges-4 running. Next (2b): Pub/Sub
streaming pull as `main` (`subscribe` + FlowControl, ack/nack), the stand-in's Pub/Sub as a grpcio server on
local credentials (gRPC's sanctioned localhost auth, so the bot token is still checked).
(17:5x UTC) step (2a) green, MERGE POINT `rw/deps-gchat` 635be96451: judges 18/0/0, ty and ruff clean, start-up probe
empty. Now (2b) Pub/Sub.
(18:0x UTC) step (2b) green, MERGE POINT `rw/deps-gchat` 354daab347: Pub/Sub on google-cloud-pubsub streaming pull
(stand-in's Pub/Sub a grpcio Subscriber on local credentials); judges 18/0/0, ty and ruff clean, start-up probe empty.
Hand-written protocol left in the package: none (no `http_client.Web` use). Checking other suites that name google_chat.
Done (deps-gchat): merge `rw/deps-gchat` 354daab347 (3 commits on 666f30cc0a). Neighbors run: test_pm_extras,
test_structure_boundaries, test_cli_fresh_install, test_tools_toolsets_vs_main: 25 passed. Not done: the full sharded
suite; transitive pins differ from `main`'s lock (grpcio 1.86.0 vs 1.84.0, protobuf 7.37.0 vs 6.33.6: the resolver's
choice under exclude-newer); `main`'s `[tool.hermes.extras-platforms]` gate table is not in this tree (the marker sits on
the pin); `main`'s in-adapter retry/backoff and Pub/Sub supervisor are left to the gateway's retry and reconnect, as before.

### matrix (helper `deps-matrix`, started 18:00)
Worktree `/home/dev/workspaces/_refs/wt2/deps-matrix`, branch `rw/deps-matrix` from `rw/deps-gchat` e421e6667a (across the
layout conversion; module names have no underscore), wrapper `/home/dev/workspaces/_refs/wt2/deps-matrix.sh`, scratch
`/home/dev/workspaces/_refs/tmp/deps-matrix/`. Files you alone write: `src/hermes/gateway/platforms/matrix/**`,
`tests/*/test_platform_matrix*.py`, the matrix stand-in, the `matrix` extra's lines in `pyproject.toml`/`uv.lock`,
this section. `main`: `mautrix==0.21.1` (client API, sync loop, media), `aiohttp-socks==0.12.0` for a proxy (Linux
marker as `main` has it); read `main`'s `plugins/platforms/matrix/adapter*.py` for how it drives mautrix (its
`Client`, the sync handlers, the store it uses with E2EE off) and `git log` on the lines that set client options.
E2EE stays off (no `[matrix-e2ee]`, no olm). `formatted_body` already goes through Python-Markdown (`message_html.py`,
merge point 2b): keep it. Order: the sync loop and the client-server REST calls (`api.py`, `rooms.py`,
`inbound.py`, `outbound.py`) onto mautrix, deleting the hand-written HTTP; commit at each green step and write the
merge point here. Imports at the top of the module that uses the library, reached only through the registry's
factory string (`hermes.gateway.platforms.matrix:create`); tokens are `Secret` (`.reveal()` at the library
boundary); TLS: the gateway installs truststore, and aiohttp's default context then trusts the OS store.
Progress (deps-matrix): (18:0x UTC) judges before: 18 passed, 0 failed, 0 skipped (`-rs`: none); ty and ruff on the package
clean (log `tmp/deps-matrix/judges-before.log`). Reading `main`'s adapter and ours next.
(18:3x UTC) MERGE POINT `rw/deps-matrix` 07668e4d73 (on a562e5c1ca, the extra + lock): the client-server API on mautrix's
`ClientAPI` (sync, send with our txn ids, upload, capped download as `main`'s media_download.py, join/leave, m.direct,
typing, read markers, redactions); `http_client.Web` gone from the package; session-level proxy (SOCKS via
aiohttp-socks) as `main`; a session middleware keeps `retry_after_ms`/`Retry-After`, which mautrix drops. Judges 18
passed, 0 failed, 0 skipped; ty and ruff clean; start-up probe (watch list + mautrix, aiohttp_socks, python_socks):
`--version`, `--help`, `gateway status`, `import hermes.gateway` load none. Next: neighbors that name matrix
(test_compat_homes, test_gateway_main_home); then whether inbound events go through mautrix's types.
Done (deps-matrix): merge `rw/deps-matrix` 07668e4d73 (2 commits on e421e6667a). Neighbors (test_gateway_main_home,
test_compat_homes, test_structure_boundaries, test_pm_extras, test_cli_fresh_install, test_tools_toolsets_vs_main): 33
passed, 2 failed, both in test_compat_homes (a config backup written by `status`/`config check`) and failing the same
at e421e6667a. Not done: inbound events and room state through mautrix's types / `handle_sync` / `MemoryStateStore`
(0.21's types carry neither `m.mentions` nor the MSC3245 voice flag, left in `unrecognized_`, and check no field types:
`body: 5` parses), so `inbound`/`rooms` still read the sync JSON themselves; a slice of its own if wanted. mautrix 0.21.1
emits a DeprecationWarning on Python 3.14 (NamedTuple keywords, mautrix/types/misc.py:108).

### teams (helper `deps-teams`, started 18:20)
Worktree `/home/dev/workspaces/_refs/wt2/deps-teams`, branch `rw/deps-teams` from `rw/deps-matrix` 07668e4d73, wrapper
`/home/dev/workspaces/_refs/wt2/deps-teams.sh`, scratch `/home/dev/workspaces/_refs/tmp/deps-teams/`. Files you alone
write: `src/hermes/gateway/platforms/teams/**`, `tests/*/test_platform_teams*.py`, the teams stand-in, the `teams`
extra's lines in `pyproject.toml`/`uv.lock`, this section. `main`: `microsoft-teams-apps==2.1.1` (5f6be7f31b) for the
Bot Framework side (its app/activity handling, outbound replies and the bot's token acquisition); `main` checks the
inbound JWT with PyJWT itself (`plugins/platforms/teams/adapter.py:181-262`): that part may stay on PyJWT as `main`
has it. Read `main`'s adapter for what it takes from the SDK and what it does itself, and `git log` on those lines.
Same rules as the other platforms: hand-written protocol (token acquisition, connector REST) deleted in the same
commits, behaviour/config/SendResult kept, the library imported at the top of the module that uses it and reached
only through the registry's factory string, tokens as `Secret`, transitive pins at `main`'s lock versions.
Progress (deps-teams): (18:2x UTC) read `main`'s adapter: the SDK does the inbound token check (its
`TokenValidator`, PyJWT's `PyJWKClient`, wrapped by `main` with a precheck, a key-fetch budget and a worker thread),
activity routing (`on_message`, `on_card_action` with an `InvokeResponse`), the bot's token (msal) and the sends
(`App.send`/`App.reply`/`activity_sender.send`); the webhook is `main`'s own server, the SDK's routes bridged into it
through an `HttpServerAdapter` (so fastapi/uvicorn are never imported). Judges before running; then the extra
(`microsoft-teams-apps==2.1.1`, its api/common/cards at `main`'s lock 2.1.1) and the lock.
(18:2x UTC) judges before: 10 passed, 0 failed, 0 skipped (`-rs`: none; log `tmp/deps-teams/judges-before.log`); ty and
ruff on the package clean. Committed a7f2ec9223 (extra + lock, new transitive packages at `main`'s lock versions; the
ones already in the lock for other extras left as they were). Plan: `teams/sdk.py` (the SDK imported with its
import-time `load_dotenv` no-op'd as `main` does, #62935; the `HttpServerAdapter` bridge into our listener; `main`'s
precheck, worker-thread validation and key-fetch budget around the SDK's validator), `__init__.py` driving `App`
(handlers, `App.send` to the conversation's verified service URL, msal for the bot token); `auth.py` deleted. The
stand-in: msal speaks only https to a known authority (instance discovery otherwise goes to
login.microsoftonline.com), so the stand-in also answers as an HTTPS proxy for login.microsoftonline.com (its own CA,
`REQUESTS_CA_BUNDLE`), adding the tenant's openid-configuration msal reads first.
(18:3x UTC) MERGE POINT `rw/deps-teams` e783008cc2 (on a7f2ec9223, the extra + lock): the SDK's token check, handlers,
`App.send` and msal; `auth.py` deleted; judges 10 passed, 0 failed, 0 skipped; ty and ruff clean. Next: the start-up
probe, then the inbound translation through the SDK's typed activities if the judges allow it.
Done (deps-teams): merge `rw/deps-teams` e783008cc2 (2 commits on 07668e4d73). Judges 10 passed, 0 failed, 0 skipped
(before 10/0/0); ty and ruff clean. Start-up probe (watch list + microsoft_teams, msal, jwt, fastapi, uvicorn, starlette,
pydantic, pydantic_settings, dependency_injector, opentelemetry): `--version`, `--help`, `gateway status` (also with
TEAMS_* set), `import hermes.gateway` load none. Neighbors (test_tools_toolsets_vs_main, test_gateway_main_home,
test_structure_boundaries, test_pm_extras, test_cli_fresh_install): 28 passed. Key-fetch budget checked in process (4th
new Entra tenant in 10 s: wait 10, so 503); PyJWT 2.15's own refresh cooldown already limits forged key ids on the Bot
Framework set. Not done: inbound translation through the SDK's typed activities (`inbound.py` still reads the posted
JSON, after the SDK has verified and validated it, carried to the handlers in a ContextVar); a connector 401 no longer
drops the cached token (msal owns the cache); the SDK warns ExperimentalWarning (HtmlWidget) at import.
