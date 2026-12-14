# Plan: model (providers, routes, wires, credentials)

Lead id `model`. Worktree `/home/dev/workspaces/_refs/wt2/model`, branch `rw/model`, wrapper
`/home/dev/workspaces/_refs/wt2/model.sh`. Brief: `notes/briefs/FRESH.md` (+ COMMON.md). Scratch:
`/home/dev/workspaces/_refs/tmp/model/` (`scripts/intended_cells.py` captures `main`'s request along its
CLI path; `providers_main.json` / `registry.json` are dumps of `main`'s provider registry and profiles).
A fresh agent resumes from this file plus `git log rw/model`.

I own `src/hermes/model/`, `tests/**/test_model_*.py`, `contracts/intended/fixtures/provider_wire_*`.
Caller: the `agent` lead (`wt2/agent`, `plans/agent.md`).

## Round 4 (2026-12-11, evening): the round-3 leftovers, the type ratchet first

**Merge point (round 4, items 1 to 5), crossed onto the main branch f1f9c6375a: `rw/model` at 5e73843aaf.**
`py_types.py --check`: no `hermes.model` row, no `hermes.agent` row (model before/after: bare_time 46 -> 0,
bare_id 18 -> 10, optional_bag 10 -> 5; baseline lowered to these, no reset). ty, ruff (F, I001, TID251) and
boundaries green. Full sharded suite at 9d264ddee7 (`_refs/tmp/model/suite-9d264ddee7.log`, main named): 61
errors, 92 failed, 4084 passed, 34 skipped, 23 xfailed; against the stack run at 2832a08433 (61/89/4065/38):
5 base failures fixed here, 8 new: three model comparisons, fixed in 5e73843aaf (`test_nous_refresh`: `main`'s pool
refresh does not mirror `tls`; two clock-minute flakes), and five property tests of other packages that found new
examples or ran slow this run (`test_core_redact` linear cost x2 at 6.01/6.13 vs < 6 under load 25,
`test_gateway_session`, `test_gateway_telegram_format`, `test_platform_slack_format`: none touches a file this
branch changed). The type ratchet test still fails for other packages' rows (written in their plans).
At 5e73843aaf, with `main` named: every `test_model_*` (differential, integration, property) plus
`test_plugins_signin_attempt` and `test_services_setup_flow`: 0 failed, 582 passed, 2 skipped (main's generic error
before its first request, unjudged; `auth list`/`status` read surfaces not rebuilt), 2 xfailed
(`_refs/tmp/model/r4/model-5e73.log`). The operator's Nous script rerun at 18:04 after the crossing: address and
code printed, "Login cancelled." after `NOUS_CHECK_WAIT=20`, next steps printed, nothing outside its scratch folder.
httpx/boto3 (deps slice 3) is the deps lead's (`rw/deps-model`, their note below); my parallel `rw/model-httpx` is
withdrawn (`plans/deps.md` "From model ~18:15": two details for them).

Brief: round-4 kickoff (items: 1 type counts under baseline without a reset; 2 recovery differential seam + plugins'
terminal sign-in on `begin_sign_in`; 3 anonymous Nous identity + `hermes auth upgrade`; 4 `PoolRow.secret` as
`Secret`, Nous refused-refresh TLS block + healed URL, pools loaded at conversation start; 5 the operator's Nous
check script). Scratch `_refs/tmp/model/r4/` (`list_types.py` lists each ratchet instance by file:line).
Started at 4a8a9c1ebd (rewrite/first-principles 5612dac08a merged; it did not contain 0b4dbd88c5).

Ratchet at the start (`scripts/lint/py_types.py --check`): hermes.model bare_time 46 (baseline 39), optional_bag 10
(6), bare_id 18 (17); hermes.agent bare_time 12 (11): the 12th is `failures._reset_window(seconds: float)`, from the
recovery helper's draft this lead merged (e4a17a2445), so it is mine.

### R4 progress log (newest last)
- a732ea11d3 item 1: sign-in progress a tagged union, Seconds/EpochSeconds, RowId, SignInOptions without its bag,
  RefreshSpec hooks as defaults; callers migrated (cli `_auth_logins`/`_auth_add`, plugins `signin.flow`, agent/tools/
  plugins `seconds()` at `Cancel.wait`/`ChatRequest.timeout`); services needed no edit. Ratchet hermes.model: bare_time
  46 -> 0, bare_id 18 -> 10, optional_bag 10 -> 6 (Classified, Route, ChatRequest, PoolRow, Provider, Sources left);
  hermes.agent bare_time 12 -> 11. Item 2b in the same commit (plugins' sign-in on `begin_sign_in`, `open(url, code)`).
- 7d240b6885 item 4a: `PoolRow.secret` is `Secret` end to end (a `str` hidden by `dataclasses.replace` in `hydrate`
  and a `str`/`Secret` mix in `dump.py` were found by reading every use: `ty` does not see either).
- 258e85692b item 4b: `RefreshSpec.settle` (Nous: the `tls` block and the inference URL checked or reset, on success
  and refusal); the recovery differential judges `tls` and `inference_base_url` now (Nous scenarios 2/2).
- 68415fe446 item 5: the operator's script, run here against the real Portal without an account (`NOUS_CHECK_WAIT=40`):
  address and code printed, "Login cancelled." after 40 s, no `auth.json`, next steps printed, only the scratch
  folder written.
- 95eab91000 item 3: free tier functions + `hermes auth upgrade`, 17/17 vs `main` at the stand-in.
- Line budget: `src/hermes/model` is 15,353 lines (wc) against 14k (14,655 at the round's start; the free tier +330,
  the rest the typed sign-in). Over before this round; the reason is the sign-in flows (+3.4k, M10) that the table
  did not foresee. Next subtraction candidates: `wire/responses.py`, the seven flows' shared device-poll code.
- 6dc54cfc0e items 4c and 2a; 8c109c2b8b baseline lowered for hermes.model only (no reset).
- Item 2a established: on the merged tree at load ~4 the "500 past the attempts" scenario passes (6 of 6 reruns of
  the failing/flaky set); at load 20-27 the old wall-clock judge failed it and two more (ours 4.9 s vs main 2.8 s for
  a 2.6 s decided wait; `main`'s monitoring thread's 1 s sleep): timing, not behavior. The judge now compares decided
  waits. "three keys ... next run" failed once at load 25 because `main`'s second run exited 1 with no output before
  its request (passes at load 4): a `main`-side flake under load, noted.
- Not done (round 4): the free tier's guest inference (re-exchange as the Nous refresh, `nous/welcome` pinned on the
  welcome host, the resolver rung above Bedrock), `main`'s machine probe and marker (`install_state`) and claim lock,
  browser challenges (`anon_challenge`), the apps handoff (`guest_handoff`, `/api/anonymous/claim`), `settle_after_
  upgrade` (config off the welcome route; nothing can be on it until guest inference exists), setup's wiring of
  "Free, start now" (services lead, interface in their plan); optional_bag 5 (Classified, ChatRequest, PoolRow,
  Provider, Sources), bare_id 10 (Nous `client_id` x3, `credential_for(provider_id)`, `_catalog._row`, five wire call
  ids); the Codex `device_code` row `main` drops (strict xfail); `PoolRow.refresh_token` still `str`.
- (superseded) item 4c: the primary's pool loaded when the `Caller` is made (`main` 8d59881a62);
  item 2a: the recovery differential compares the waits each side decided (load cannot move them).

- 17:10 resume after the fifth stop: crossed the layout conversion (0c0132456e merge P, codemod, `-s ours` CONV,
  merge f1f9c6375a; conflicts were imports, REASONS.md's moved row, `auth add`'s plugin type (`Found`, main) on this
  round's body); 9d264ddee7 `free_tier` declared in `login.__all__` (boundaries green). `py_types --check` at the
  merge: no `hermes.model` or `hermes.agent` row; the main branch's other rows (core, cron, gateway, rpc, services,
  store) are written in their plans with their lines (`_refs/tmp/model/r4/ratchet-main-f1f9c6375a.txt`).

### R4.6 Restatement: provider HTTP on httpx, Bedrock on boto3 (deps slice 3; taken back by deps at 17:25, mine withdrawn)
What for the user: a model call goes through the library `main` uses, configured as `main` configures it, so what
`main` handles (SOCKS proxies, HTTP/2-free keep-alive pooling, an AWS profile with SSO, `credential_process`,
assume-role or instance metadata, a provider's own CA bundle or `ssl_verify: false`) works here too. Must never:
change a byte sent (the wire snapshots and the 78-provider fixtures judge), change an error's words, load httpx on
`--version`/`--help`/to the prompt, or leave the hand-written client behind. `main`: `agent/process_bootstrap.py`
`build_keepalive_http_client` (Timeout connect 15, write 15, pool 10, read per call; env-only proxy, trust_env off),
`agent/bedrock_adapter.py`. Order: merge `rw/deps` 3ba92a88ae (its `core.tls` already in `client.py`), then
httpx + httpx-sse in `client._post_events` (delete `wire/sse.py`), then boto3 (delete `aws_auth.py`,
`wire/eventstream.py`).

### R4.1 Restatement: the sign-in attempt as a tagged union (before code)
A sign-in attempt is one person proving who they are to a provider, watched by a client (terminal, desktop, RPC,
setup). What the client needs at each moment is one of a few states, and each state has exactly the data it needs:
talking to the provider (nothing to do yet); a page to open whose browser redirect lands on a local callback;
a question to answer (a pasted code, a yes/no); a device code to type at a page while Hermes polls; and four ends
(signed in, denied by the user, expired, failed) plus cancelled by the one who started it. Today one class with four
optional fields (`Progress(state, prompt, signed_in, failure, expires_at)`) and a prompt with six fields whose
combinations mean those states; a client must know which combinations are legal. After: one frozen class per state
with a `kind` (the `State` enum member, so `MOVES` stays the transition table), `type SignInProgress = ...`, matched
with `assert_never`. Durations are `Seconds`, instants `EpochSeconds`, pool row ids `RowId` (a checked brand).
`SignInOptions` loses its bag: TLS is one `Tls` value (`main`'s `tls` block), the Portal's overrides are text with
"" = default, `import_shared` an enum. Must never: change a line the terminal prints or a byte stored. Callers
migrated in the same commits: `hermes.cli.commands._auth_logins` (`hermes auth add`), `hermes.services.setup.commands`.
References: the kernel's `Read = Found | Missing | Corrupt` (`src/hermes/core/README.md`), pi-mono's `AuthEvent`
union (read in R3.3).

### R4.3 Restatement: the Nous free tier and `hermes auth upgrade` (before code)
What it is for the user: a first install can chat with no account and no key. `hermes setup`'s chooser offers
"Free, start now" first (only for a person at an interactive terminal, on a machine this OS user never used Hermes
on, with no provider and no Nous identity, and `nous.guest` not switched off); choosing it mints an anonymous Nous
account (`POST /api/anonymous/create` -> an `anon_` credential shown once), stored as `providers.nous` with
`auth_method: anonymous`, stamped `welcome_claim: true`, copied to the shared store, and the machine is marked so the
trial is never claimed twice. A chat then exchanges the `anon_` credential for a short JWT (`POST
/api/anonymous/token`) and talks to the welcome host (`welcome-api.nousresearch.com`, model `nous/welcome`); there is
no refresh token, the credential is re-exchanged. Users never see "guest"/"anonymous": surfaces say "Nous · free
tier". `hermes auth upgrade` (and `/login` in a chat) is the plain Nous device sign-in with its own words ("Sign in
with a Nous account to unlock more models and tools.", "Do not share this code.", "Signed in as <email>."), saved as
a Nous login (`auth_method: oauth_device_code`), then moves the config off the free tier's model and host. Inputs:
the Portal's answers, the home's files, the machine marker. Must never: mint as a side effect of reading status or
resolving a route; mint twice per OS user; send an account token to the welcome host or a guest token to the paid
host; contact the real service in a test. Hard: `main` spreads this over 3,000 lines (`anon_auth`, `anon_sign_in`,
`anon_challenge` (browser checks), `install_state` (a probe of every Hermes root on the machine), `welcome_trial`,
`guest_handoff` (connectors)); connectors and browser challenges are not built in this tree.
This round (scope): `credentials/login/free_tier.py` (mint, exchange, the refusal table and `main`'s words, claim =
reconcile with the shared store, mint, persist), and `hermes auth upgrade`, each judged against `main` at the
stand-in (`tests/differential/test_model_free_tier_vs_main.py`). Not this round: guest inference (re-exchange as the
Nous refresh, the welcome route pin), the machine probe beyond this home, browser challenges, connectors handoff.
References: `main` itself (this is a protocol to a service, the shapes are the service's); the sign-in union above.

## Round 3 (2026-12-11): who the user is signed in as

Brief: the round-3 kickoff (items 1-6 below are its items). Scratch `_refs/tmp/model/r3/`. Real homes are
private: only counts, key names and shapes here. Started at a0db6b849f (fast-forward of rewrite/first-principles).

**Merge points:**
- **rw/model at 393bc50dc5** (main 6b35754420 merged in): the sign-in shape is settled (interface table "Sign in");
  item 2 (`auth.json` bytes), named endpoints, the Keychain reader, the lazy root. Green: every
  `tests/{integration,property}/test_model_*.py` (1 xfail, 1 skip; `_refs/tmp/model/r3/resume/merge-suite.txt`),
  plus `test_rpc_settings.py`, `test_services_setup_route_switch.py`, `test_plugins_signin.py`. For callers: the
  modules `hermes.model.resolve`/`.inventory` are now `routing`/`views` (import from the root).
- **rw/model at 9c7d0684a8**: item 1's table has no unnamed mismatch. Real homes, 105 routes (model 56, delegation
  33, fallback 16): same 93; plugin providers 12 (copilot 7: the labs plugin since `main` 1da2eb42dc; morph 5: an
  old-contract plugin), both the plugins lead's. Before this round (routes2): same 47. Evidence
  `_refs/tmp/model/r3/routes5.log`, `routes5-recount.txt`. Item 4: `models.list` lists `inventory().picker`; the
  TUI judge's two screens now show `main`'s rows 33-49 by number and name (only the scroll window differs: tui's).
- **rw/model at a1ba9cd9b9**: item 5 (recovery by provider) merged and judged; the OpenRouter key-shape rule. Green:
  every `tests/{integration,property}/test_model_*.py` + `test_rpc_settings.py` + `test_plugins_signin.py`
  (`_refs/tmp/model/r3/resume/suite-recovery.txt`); recovery differential vs `main` 34 match, 1 strict xfail (Codex
  `device_code` row), 1 unjudged, 1 timing flake under load (passed on rerun); auth differentials 50/50
  (`diff-auth.txt`); OpenRouter keys 7/7; live (OpenRouter, operator's key, no-cost calls) 3/3 on both programs
  (`_refs/tmp/model/r3/live/result.txt`). Latest: **rw/model at 0b4dbd88c5** (+ kernel `Secret`, ratchet Any
  counts under baseline, `failure_of` at the root). Known: `scripts/lint/py_types.py --check` is over for `hermes.model`
  (round-3 code; being brought down next), as for agent, plugins and hermes_plugin on other branches.
- b70f7c572e: `Route.api_key` and `Credential.secret` are the kernel's `Secret` (`hermes.core.secret`); `.value` became
  `.reveal()` at the 23 places a credential leaves (wires, token request, probes, image tools, doctor, ACP, REPL).
  Next for the boundary: `PoolRow.secret` (still a `str` with `repr=False`; 41 reads).
- Type ratchet for `hermes.model` (`scripts/lint/py_types.py`): `Mapping[str, Any]` -> `Mapping[str, object]`/`JsonMapping`
  where values are only read with isinstance (credentials/**, fallback, vision, routing, views, _named, keychain,
  signin); the Keychain hooks are one `OtherCopy` value. any 637 -> 545 (baseline 607), any_map 505 -> 417 (479).
  Still above: bare_time 46 (39), optional_bag 10 (5), bare_id 18 (17): `Classified` (status, retry_after,
  resets_at, window_at), `SignInOptions`, `Progress`, `Sources` (home, user_home, keychain) want tagged unions or
  required fields, and the round-3 `seconds`/`timeout` parameters want `units.Seconds`; both change the settled
  sign-in interface, so they wait for the next round (or the overall lead's `--reset` at the merge, the documented
  path for branches cut before the count existed).
- 0b4dbd88c5 services' asks: `failure_of` at the root, `retry=` for the command the Nous words name.
- Item 6 re-measured after the rename (load 48, so absolute numbers are high; 9 runs each, `imp/resume.txt`): bare
  interpreter 15 ms, `import hermes.model` 23 ms (the root loads no submodule: `test_model_root.py`),
  `from hermes.model import resolve` 112 ms, `import hermes.tools` 140 ms.
- **Merge point: rw/model at 0b4dbd88c5** (everything above; suites green at b2f81ada20,
  `_refs/tmp/model/r3/resume/suite-types.txt`; signin and root tests at 0b4dbd88c5).
- Not done this round: `hermes auth upgrade` (`main`'s anonymous Nous identity, `hermes_cli/anon_auth.py`, 1,181
  lines: guest minting, the welcome trial, connectors; a slice of its own); `PoolRow.secret` as `Secret`; the
  bare_time/optional_bag ratchet counts (above); the Nous refresh's `tls` block and healed inference URL after a refusal,
  and the Codex `device_code` row `main` drops (compat finds 2 and 3, named in the recovery differential); `main`'s
  load of every pool at conversation start (compat find 4). `rw/model-copilot` is abandoned (Copilot is a plugin).

### R3.1 Restatement: routes on real homes (item 1, before code)
A person's home names a model in `config.yaml` (`model:` block, `providers:` and `custom_providers:` entries,
`fallback_providers`), keys in `.env` and the environment, and sign-ins in `auth.json`. The route is what a
turn does with that: which provider, which URL, which wire, which model id, and which credential (env var name,
pool row id, `providers.<id>` login, a file another tool keeps). Inputs: the home's files; output: one route
per profile and config generation, or the reason there is none. State: none (resolution is pure; `main` may
refresh on the way, which the judge records but does not count as the route). It must never send a key to an
endpoint it was not issued for, or show a route `main` would not take. Hard: `main` resolves in several places
(`runtime_provider.resolve_runtime_provider`, the pool, the named-provider layer `providers:` v12 and
`custom_providers:`), may touch the network (Nous/Codex refresh, Copilot exchange) and migrates config on start;
the judge runs both sides offline on copies and compares only the route fields by name.
Judge: `scripts/model/routes_vs_main.py` (main side imports `main`'s resolver in `main`'s venv on a copy;
rewrite side `resolve(turn_request(config), environ, auth=snapshot)`), a table of counts plus every distinct
mismatch named.

### R3.2 Restatement: `auth.json` as `main` writes it (item 2)
`auth.json` is shared with `main` (a user can go back, or run both). A read then write that changes nothing
semantically must leave the file byte for byte as `main` would write it: keys in the order they were read,
`version` set in place (first in a new file: `main`'s empty store is `{"version": 1, "providers": {}}`),
`updated_at` set in place (appended when new), `json.dumps(indent=2, ensure_ascii=False)` with no trailing
newline, surrogates escaped as `main` falls back. Unknown providers, unknown fields and their order survive.
A command that only displays never writes unless something is stale (the compat lead's fingerprint re-sync is
`main`'s own write). Judge: a property (generated documents, read-change-nothing-write is identity; a change
to one row leaves every other byte path) and a check on the six real `auth.json` files by hash of the
non-redacted structure.

### R3.3 Restatement: sign-in as functions (item 3)
Signing in turns "the user proves who they are somewhere else" into a stored credential. From the user's
side: they run `hermes auth add nous`, `hermes model`, `hermes setup`, the desktop's provider screen or the
TUI; they are told to open a URL, maybe type a code, maybe paste one back, or a browser tab lands on a local
callback; then the provider works. Inputs: the provider, options (portal URL, `--no-browser`, TLS, label),
the user's answers. Output: a login stored in `auth.json` as `main` stores it (`providers.<id>` and/or a pool
row), or a typed failure (denied, expired, unreachable, refused) in `main`'s words. State: one attempt, alive
between start and result: `started -> waiting for user (open/type/paste/callback) -> polling -> done |
failed | cancelled | expired`. It must never: store half a login, store a credential for the wrong
provider, block a server thread without a way to cancel, print or read the terminal itself (the console is
one driver among several), or spend a refresh token twice across processes. Hard: one shape must serve a
terminal (blocking, prints `main`'s lines), an RPC server (non-blocking, resumable from another call, many
attempts at once) and a plugin's own sign-in; flows differ (RFC 8628 device code: Nous, Copilot, xAI,
MiniMax; OpenAI's own device code: Codex; PKCE with a pasted code: Anthropic; PKCE loopback: Codex browser,
OpenRouter, Google; adopt another tool's file: Qwen CLI, Claude Code, Keychain; cloud credential chains:
Bedrock, Vertex, Azure, AI Gateway).

References read (untrusted, read only):
- **httpx** `httpx/_auth.py` (`Auth.auth_flow(request) -> Generator[Request, Response, None]`,
  `sync_auth_flow`/`async_auth_flow` drivers). Took: a flow is a generator the caller drives, so the same
  flow runs under a blocking driver and a non-blocking one; the flow never does the waiting itself.
  Rejected: yielding the HTTP requests too (sans-IO all the way): the token endpoints are already behind an
  injected `Post` that tests point at stand-ins, and yielding them would double every flow's step count.
- **pi-mono** `packages/ai/src/auth/types.ts` (`AuthPrompt` text/secret/select/manual_code, `AuthEvent`
  info/auth_url/device_code/progress, `OAuthAuth.login(interaction)` + `refresh` + `toAuth`, the store's
  `modify` as the only write path) and `auth/oauth/github-copilot.ts`. Took: the vocabulary of what a user is
  asked (open a URL, type a code, paste a code back, a secret, a choice, progress text) as typed values; the
  split "the flow produces a credential, the store owns persistence and refresh under its lock". Rejected:
  callbacks with an AbortSignal (an RPC client cannot answer a synchronous callback; a generator suspends
  between calls with no thread held).
- **Home Assistant** `helpers/config_entry_oauth2_flow.py` (implementation turns external data into a
  token; the host stores and refreshes). Took the same split for plugin sign-ins.
- **The plugins lead's R2.2** (`plans/plugins.md`): `sign_in(ui) -> Credential`, `refresh(credential)`.
  The agreed type is written in both plans (R3.3 design below, and their "From model").

### R3.3 Design (as built): `hermes.model.credentials.signin`
Decision after reading the flows: a flow stays straight-line code against a `Console` (as the plugins lead's `sign_in(ui)`
and pi's `login(callbacks)`), and `begin` runs it on a thread behind a console of its own, so the external shape is
UI-free and pollable without rewriting every flow as a generator (httpx's shape was the alternative; rejected for the
churn, kept as the reference for "the caller drives"). Cancellation is cooperative at every wait (`Console.stop`,
`Loopback.wait(stop=)`, `Console.sleep`), so a cancel lands within one poll interval.
- `begin(provider, store, sources, options, *, post, console, flow) -> Attempt`; `Attempt.progress(wait) -> Progress(state,
  prompt, lines, signed_in, failure, expires_at)`, `.answer(text)`, `.cancel()`, `.wait()`. `State`: STARTING -> ACTING ->
  DONE | FAILED | CANCELLED | EXPIRED (`MOVES`). `Prompt(url, user_code, callback, question, secret, expires_in)`.
- `sign_in(provider, store, sources, console, options, *, post, flow) -> SignedIn(provider, label, row_id, source)`: the
  terminal path (`hermes auth add` now calls it; output and files unchanged vs `main`, differentials green).
- `failure_of(error, provider, home_name, in_profile=) -> Failure(code, message, relogin)`: the terminal's words.
- `SignInOptions(label, open_browser, browser, timeout, portal_url, inference_url, client_id, scope, insecure, ca_bundle,
  import_shared)`; `add_row(store, provider, fields)`, `set_login(store, provider, state)`.
- **Plugin sign-in (agreed type, also in `plans/plugins.md` "From model")**: a plugin's `[[provider]] sign_in =
  "module:function"` is `function(ui: SignInUI) -> Credential`, straight-line; `SignInUI.show(text)`, `.open(url, code="",
  expires_in=None)`, `.ask(question, secret=False)`, `.wait(seconds)`, `.now()`; every call may raise `Cancelled`.
  `Credential(kind "oauth"|"api_key", secret, refresh_token, expires_at, label, extra)`. The host runs it with
  `begin(provider, ..., flow=plugin_flow(function))` (or `sign_in(..., flow=...)` in a terminal); the result is a pool
  row of the plugin's provider, source `manual:plugin`. Its `refresh = "module:function"` becomes
  `RefreshSpec(provider, ..., exchange=lambda record: Tokens | Refused)`, passed as `refresh(store, GrantRef(provider,
  row_id), spec=...)`: called under the store lock after the intent record, so a plugin refresh is single-flight across
  processes like every other. A plugin names only its own provider's rows (the host passes only its provider id).

### R3 progress log (newest last)
- 33acf3bb5c item 2: `auth.json` bytes as `main` writes them (`render`, `normalized` in `main`'s key order); CFG-NOOP-SAVE
  property vs `main`'s load-change-save oracle (broken variant `_refs/tmp/model/r3/evidence/auth-bytes-broken.txt`);
  `scripts/model/auth_roundtrip.py` 6 of 6 real files lossless and byte-equal to `main`'s save. `auth list` on copies
  of the three homes: the one write it makes (fingerprint re-sync of redacted keys) is `main`'s write, field for field
  (after dropping `model_cooldowns: null`, which `main` never writes); a second run writes nothing; output equal (after
  an unknown plugin provider's `env:` row no longer reads its variable, as `main`).
- Helper `rw/model-recovery` (wt2/model-recovery) started on item 5 (recovery scenarios vs `main` + live checks).
- Route judge `scripts/model/routes_vs_main.py` (+ `_route_probe_main.py`, `_route_probe_rewrite.py`, `_route_names.py`):
  `main` is told its stored tokens are live (redacted copies hold no JWT); every redacted secret made distinct per
  place; credential named by where its value is found. **Before** (routes2, at 33acf3bb5c, 105 routes: model 56,
  delegation 33, fallback 16): same 47; plugin providers (plugins lead) 42 (directsdk 37, morph 5); copilot 7
  (fallback); named endpoints 9 (`custom:<key>` 4 refused, bare key 3 resolved to the built-in its name aliases
  (`nemotron` -> nvidia) instead of the user's entry, v12 `providers:` key 2 refused); `custom:morph` 1 (fallback).
- 3c98ab48dd named endpoints (`_named.py`; callers pass `config=` on `RouteRequest`): routes3 = same 56, copilot 7,
  plugin providers 42 (directsdk 37, morph 5; plugins lead), no other mismatch. `test_model_named_routes_vs_main.py` 13/13.
- 5a4684c0e7 sign-in as functions (R3.3 design above), plugin sign-in type agreed (both plans); login states vs `main`
  4/4 (Nous expired/non-JWT signed out in `main`'s words; Codex expired pool row logged in); `Inventory.picker` in
  `main`'s order/membership/names (`test_model_picker_vs_main.py`, fresh + keys; REASONS row for the custom label).
  Item 4 for the rpc lead: list `inventory(home, config, environ).picker` (view `.label`, `.usable`) in `models.list`.
- Helper `rw/model-copilot` (wt2/model-copilot) started: Copilot built in (row, exchange, device sign-in, snapshot cells
  from `main` at 1da2eb42dc^, route judge's 7 copilot fallbacks).
- Item 6 (import cost; load 24-26 from both helpers' runs, so absolute numbers are high; hyperfine 15 runs each, two
  more rounds in reverse order agree): `--version` and `--help` import nothing of `hermes.model` (before and after).
  `import hermes.model`: 103-116 ms median before -> 13-19 ms after (bare interpreter 12.6 ms): the root and
  `credentials` now load a name's module on first use (PEP 562). `import hermes.tools` (the REPL's banner, i.e. the
  first prompt): 157-180 ms -> 97-103 ms (it needed only `Cancel` and `ToolCall`). `from hermes.model import resolve`
  70 ms: the table and resolver, no wire, no sign-in flow. Evidence `_refs/tmp/model/r3/imp/` (bench*.json, run.sh).
- Keychain (not checkable on Linux): `credentials/keychain.py` reads/updates Claude Code's item through `security`
  as `main`; the claude_code grant reads the fresher of item and file, a refresh mirrors the rotated pair into the
  item that held the spent token (metadata kept), and is refused when the item cannot be read while the token is
  Claude Code's. Judged with a stand-in `security` program (`tests/integration/test_model_keychain.py`, 4 tests;
  broken variant `_refs/tmp/model/r3/evidence/keychain-broken.txt`). A person on a Mac: `security find-generic-password
  -s "Claude Code-credentials" -g` before and after `hermes auth status anthropic`, then a turn on anthropic.
- Operator's Nous test: `scripts/model/nous_signin_check.sh` (fresh scratch home, `auth add nous --no-browser`,
  `auth status nous`, one `-z` turn on deepseek/deepseek-v4.1-flash).
- (12:00 UTC: the usage window closed; the keychain, lazy root and the auth-status differential were saved as wip
  d2b2088002, unverified.) Resumed 12:05: the wip's lazy root broke 182 model tests ("'module' object is not
  callable": the import system sets `hermes.model.resolve`/`.inventory` to the submodule once anything imports it,
  shadowing the lazily exported functions). Fix: modules renamed `resolve.py` -> `routing.py`, `inventory.py` ->
  `views.py` (function names unchanged); `tests/integration/test_model_root.py` fails on the wip tree
  (`_refs/tmp/model/r3/evidence/root-broken/result.txt`). `Places.keychain`/`Sources.keychain` typed
  `Keychain | None`. Merged rewrite/first-principles 6b35754420 (REASONS rows, status.py, the root's new
  `Catalog`/`Transport`/`catalog`).
- Copilot verified out of `main`'s core (1da2eb42dc "remove GitHub Copilot from core (now the github-copilot labs
  plugin)"): not ported; `rw/model-copilot` holds nothing and is abandoned. The route judge's 7 copilot fallbacks
  are the plugins lead's (plugin provider), named as such.
- Reviewed the plugins lead's API 1.1 changes in this package (`Transport` rows, `Catalog.with_rows`, `Classified.fallback`,
  `Reason.plugin_unavailable`, `table=` through resolve/credential_for/Caller): kept as they are. Their terminal sign-in
  (`hermes.plugins.signin`, `TerminalSignIn`) does not run on `begin_sign_in`; a desktop/RPC sign-in of a plugin provider
  should be `begin_sign_in(provider, ..., flow=plugin_flow(function))` (note in plans/plugins.md).
- d4ed5ce31a `inventory(..., table=)`; route probe builds the profile's plugin table as `agent._open` does; route judge
  treats an external-process provider (`process://<id>` in `main`) as matching on provider, wire, model. routes5: 93 same
  of 105, 12 plugin providers (copilot 7, morph 5). `models.list` iterates `.picker` (rpc's ask; test comment updated).
- OpenRouter key shapes (compat's find, `main` b085de8e3c/a87d314e44): an `sk-or-` value in `OPENAI_API_KEY` is
  OpenRouter's (auto picks openrouter; a named openrouter route sends it unless `OPENAI_BASE_URL` binds it elsewhere);
  before, "auto" sent that OpenRouter key to api.openai.com. `Provider.shaped_keys` (data). Differential
  `test_model_openrouter_keys_vs_main.py` 7/7 (2 failed before the change).
- Item 5: merged the recovery helper's draft (rw/model-recovery e4a17a2445, never committed by it) at 37 scenarios;
  recovery differential at the merge (`_refs/tmp/model/r3/resume/recovery-diff-1.txt`): all match but two: "429 with
  anthropic-ratelimit-tokens-reset 20 s out on the only key" is a timing flake under load 34 (gap 4.9 s vs `main`'s
  2.4 s twice, then 2.66 s and a pass: the backoff itself is 2-3 s; the rest is start-up of the pool under load), and
  "Anthropic 429 ..., two keys" where `main` fails before its first request in the harness (now `unjudged`, skipped
  with the reason). a1ba9cd9b9: a refused refresh records `main`'s `last_auth_error.reason`
  (`credential_pool_refresh_failure` in a turn's recovery, `runtime_refresh_failure` elsewhere; compat's find 1);
  the differential now judges it (refresh scenarios pass). Still set aside by name: Nous's `tls` block and the healed
  inference URL after a refused Nous refresh; the Codex `device_code` row `main` drops (strict xfail).

## Interface table

Import from the package root only (`from hermes.model import resolve`). Everything below is in `__all__`.

### Resolve a route (main model, side tasks, fallback, subagents)

| Name | One line |
|---|---|
| `RouteRequest(provider="auto", model, base_url, api_key, reasoning, purpose, task, config, client_version, local_runtime)` | What a caller asks for. `provider` "" = an endpoint known only by its URL; "auto" = `custom` when a base_url is given, else OpenRouter's key, else the first provider whose key is set. `reasoning` None = unset (the provider's main-loop default applies). `config` is the merged config (side tasks read `auxiliary.<task>` and the main `model` section from it). |
| `RouteRequest.from_section(section, agent_section=None, **overrides)` | A config section of the usual shape (`model`, `auxiliary.<task>`, a fallback entry, `delegation`): `provider`, `default`/`model`, `base_url`, `api_key`, `reasoning_effort` (else `agent.reasoning_effort`). |
| `resolve(request, environ) -> Route` | The one resolver. Pure: no network, no auth.json yet. Raises `RouteError(problem)`: `RouteProblem.UNSUPPORTED` (no such provider), `MISSING` (no model or endpoint). |
| `Route(provider, model, endpoint, api_mode, api_key, reasoning, quirks, purpose, task, headers, timeouts, stream_usage, client_version, local_runtime)` | One resolved way to call a model; `model` is the id the wire sends; `quirks` the provider row for this model. A switch replaces the whole value. `route.without_stream_usage()` after an endpoint refuses `stream_options`. |
| `Reasoning(enabled, effort)`, `parse_reasoning(raw)` | The reasoning setting; `parse_reasoning` reads `reasoning_effort` as users write it (false/none/disabled off, ladder words, a dict verbatim). |
| `Purpose` (`MAIN`, `AUXILIARY`), `ApiMode` (`CHAT`, `ANTHROPIC`, `RESPONSES`, `BEDROCK`, `GEMINI`), `Timeouts(connect, read, total)`, `Secret` | |
| `providers() -> tuple[Provider, ...]`, `Provider` | The provider table rows (`providers.toml`): id, display name, wire, base URL and its env override, key variables, sign-in kind, quirks. |

### Call a model

| Name | One line |
|---|---|
| `ChatRequest(messages, tools, session_id=None, max_tokens=None, temperature=None, timeout=None, extra_body=None)` | The conversation in the transcript's chat-completions shape plus per-call settings. **Pass `session_id`**: it is the sticky-routing key (OpenRouter, Nous), the relay affinity header (OpenCode), the Nous conversation tag, the Qwen session metadata and the prompt-cache-key scope. |
| `build_request(route, request, *, stream=True) -> HttpRequest(method, url, headers, body, timeout)` | The exact request a route sends. Pure. |
| `complete(route, request, environ, *, on_delta=None, cancel=None) -> AssistantTurn` | One streaming call. Raises `ModelError` (classified) or `Cancelled`. |
| `AssistantTurn(text, tool_calls, finish, usage, reasoning, truncated, reasoning_details, partial)` (`partial`: the stream ended before the reply did, finish LENGTH, 39fe7bfe18), `ToolCall(id, name, arguments)`, `Usage`, `Finish`, `TextDelta`, `ReasoningDelta`, `Delta` | The reply folded from a stream. |
| `ModelError.classified -> Classified(reason, status, message, retry_after)`, `.stage` ("connect"/"request"/"stream"/""), `.ladder`, `.action`, `Reason`, `Action`, `classify(status, message, retry_after, *, code="")` | Why a call failed and the recovery steps in order (`errors.toml` + `REASON_LADDERS`); `action` is the first. |
| `fallback_chain(config, environ) -> tuple[RouteRequest, ...]`, `scoped_chain(inherited, declared, *, pinned, environ)`, `dropped_entries(config)` | The FALLBACK step's routes: `fallback_providers` then legacy `fallback_model`, each route once; a pinned owner never borrows. |
| `auxiliary_request(config, task, main) -> RouteRequest` | A side task's route: `auxiliary.<task>`, else the conversation's provider with its side-task model (`Provider.aux_model`). |
| `context_window(model, provider="", configured=None) -> int` | Tokens a model sees at once: configured, provider-enforced, table (`models.toml`), else 256K. |
| `Caller(primary, environ, *, store, chain, policy, config)` (`.route`, `.complete(request, on_delta, on_notice, cancel)`, `.begin_turn() -> Restored \| None`, `.close()`) | One conversation's routes and the ladder steps that are the model layer's: wait (`Retry-After`, else jittered backoff; recovery cycles for transient outages), refresh a refused login, rotate the pool, fall back along the chain, the 5xx non-streamed probe. Raises `ModelError(classified, attempts=, route=)` when it gives up or the step is COMPRESS. |
| `RetryPolicy(max_retries=3, recovery_cycles=5)`, `RetryPolicy.from_config(config)` | `agent.api_max_retries`, `agent.auto_recovery_cycles`. |
| `Notice` = `Waiting(reason, delay, attempt, attempts, cycle, cycles)` \| `Dropped` (a `Waiting`: an in-stream reopening) \| `Rebuilt(provider, kind, delay)` \| `Rotated` \| `Refreshed` \| `FellBack(previous, route, reason, detail, cooldown)` \| `Restored(previous, route)`; each `.text()` | What recovery did, with `main`'s line for it (`Waiting` without a cycle: `main` shows it only when the turn fails; `Rotated` shows nothing). |
| `inventory(home, config, environ, *, request=None, now=None) -> Inventory(route, problem, providers)` (b0836b802c; merge point 1a44f7b74f) | READ-ONLY view for `hermes status`, `doctor`, pickers: the next turn's route (resolved as a turn does), each provider's `ProviderView(id, label, state, source, endpoint, models, until)` with `.configured`/`.usable`; never writes, seeds or refreshes. |
| `CredentialState` (`READY`, `REFRESH_DUE`, `COOLING`, `SIGN_IN_AGAIN`, `MISSING`), `models(provider)`, `turn_request(config)` | A provider's credential as a turn would find it; the models its picker offers (`catalog.toml`, `main`'s static catalog); the `RouteRequest` a turn makes of the `model` section. |
| `complete(..., stream=False)` | One non-streamed call (chat wire: recovery's 5xx probe; Bedrock `/converse`: side tasks as `main` sends them, fcbb994bec). |

#### Who owns each step of the error ladder (same table in `plans/agent.md`)

| Step | Owner | Where |
|---|---|---|
| RETRY (backoff, `Retry-After`, recovery cycles, 5xx probe) | model | `recovery.Caller` |
| REFRESH (an OAuth grant after 401) | model | `Caller` -> `credentials.refresh` |
| ROTATE (next pool key on 429/402/401) | model | `Caller` -> `Pool.mark` + `select` |
| REPAIR (reshape the request) | model | `wire.repair` (rw/model-wire), resent once per reason by `Caller` |
| FALLBACK (next route; primary again next turn) | model | `Caller` |
| COMPRESS | agent | `_turn._request` on `ModelError` whose action is COMPRESS |
| ABORT (the words) | agent | `hermes.agent.failures.model_error(classified, error.route, attempts=error.attempts, ...)` |
| `Cancel`, `Cancelled` | The stop signal of one unit of work. |
| `canonical_arguments(text) -> str \| None` | The stored and resent form of a call's arguments. |

### Credentials (`hermes.model.credentials`, `AuthStore`/`AuthSnapshot`/`Credential` also at the root)

| Name | One line |
|---|---|
| `AuthStore.at(home)` (`read() -> AuthSnapshot`, `transact(change)`, `apply(provider, row_id, op)`, `holder(provider, row_id)`) | A named profile's store borrows the root's sign-ins per provider as `main` does (`snapshot.borrows(...)`, `Lent`; a borrowed grant refreshes on the root's store; b71e727d6e). `auth.json` v1: locked re-read, change, atomic 0600 replace; unknown fields kept; corrupt reads as empty, writers refuse. |
| `Pool(store, provider, environ, strategy=...)` (`seed`, `select(endpoint)`, `rotation(endpoint)`, `mark(id, Failure)`, `reset`, `remove`, `add`, `flush`, `close`) | The provider's keys and logins; per-row versioned ops; rotation offers each row once; use counts flushed every 16 picks and on close. |
| `refresh(store, GrantRef, post=urllib_post, ...)`, `SignInRequired`, `RefreshUnavailable` | Single-flight OAuth refresh (intent record before the POST; a crash leaves "sign in again", never a re-POST). Codex built; Nous, Anthropic, xAI, Qwen, MiniMax are one `RefreshSpec` each (endpoints/client ids in the M5 notes). |
| `credential_for(store_or_snapshot, provider, endpoint, environ) -> Credential \| None` | Env key, pooled key or live login, only for the endpoint it was issued for; `resolve(..., auth=snapshot)` calls it and puts it on `Route.credential`. |

### Sign in (SETTLED 2026-12-11, round 4 shape at rw/model a732ea11d3; every name at the root, `from hermes.model import ...`)

| Name | One line |
|---|---|
| `sign_in_providers() -> frozenset[str]` | Providers with a built-in sign-in: nous, openai-codex, anthropic, xai-oauth, qwen-oauth, minimax-oauth, openrouter. A plugin provider brings its own (`plugin_flow`). |
| `SignInSources(environ, config, home, user_home, keychain)` | Where a sign-in may adopt an existing login from (shared Nous file, Claude Code, Qwen CLI, the macOS Keychain). |
| `SignInOptions(label="", open_browser, browser, timeout: Seconds \| None, portal_url="", inference_url="", client_id="", scope="", tls=SignInTls(insecure, ca_bundle=""), import_shared=SharedLogin.ASK)` | `main`'s `hermes auth add` flags as one value; "" = the default. |
| `begin_sign_in(provider, store, sources, options=SignInOptions(), *, post=, flow=None) -> SignInAttempt` | UI-free: runs the flow on its own thread. For an RPC server, a desktop screen, `hermes setup`. |
| `SignInAttempt.progress(wait: Seconds = 0) -> SignInProgress`, `.answer(text)`, `.cancel()`, `.wait(timeout: Seconds \| None)` | Poll (blocks up to `wait` for a change), answer a question, cancel (lands within one poll interval; nothing is stored). |
| `SignInProgress` = `SignInWorking` \| `AwaitingBrowser(url, callback, expires_at)` \| `AwaitingAnswer(question, secret, url)` \| `Polling(url, user_code, expires_at)` \| `SignInDone(signed_in)` \| `SignInDenied` \| `SignInExpired` \| `SignInFailed` \| `SignInCancelled` (each `(failure)`) | A tagged union: match it with `assert_never`. Every variant has `lines` (`main`'s terminal lines so far) and `kind: SignInState` (the `MOVES` table is over kinds). `callback` "" = the page shows something to paste back. `expires_at: EpochSeconds \| None`. |
| `SignedIn(provider, label, row_id: RowId \| None, source)` | Stored: `providers.<id>` and/or a pool row, as `main` stores it. |
| `SignInFailure(code, message, relogin)`, `failure_of(error, provider, home_name, in_profile=, retry=)` | Denied, expired, unreachable, refused, in `main`'s words. |
| `sign_in(provider, store, sources, console, options, *, post=, flow=None) -> SignedIn` | The terminal driver (`hermes auth add`): prints `main`'s lines on `console`. |
| `SignInUI` (`show`, `open(url, code="", expires_in: Seconds \| None)`, `ask(question, *, secret=False)`, `wait(delay: Seconds)`, `now() -> EpochSeconds`), `plugin_flow(function) -> SignInFlow` | A plugin provider's own sign-in: `function(ui) -> row fields` (`hermes.plugins.signin.flow(found)` words them as `hermes auth add` stores a plugin credential); `ui` satisfies `hermes_plugin.provider.SignIn` (`open(url, code="")`). |
| `RowId`, `row_id(text)` | A pool row's id (`credential_pool.<provider>[].id`), checked once; every pool method takes one. |

Free tier (`hermes.model.credentials.login.free_tier`, not at the root yet): `claim(store, places, post, Client(version),
now=)`, `exchange(...)`, `apply_exchange(...)`, `Refused(code, retry_after)` (`str()` = `main`'s words), `upgrade(console,
post, timeout=, open_browser=) -> Upgraded(state, email)`; `hermes auth upgrade` (`hermes.cli.commands._auth_status.upgrade`).

Not sign-ins (no browser step in `main`): bedrock, vertex, azure-foundry, ai-gateway read cloud credential chains; kimi-coding,
stepfun are keys. Copilot is a plugin (left `main`'s core in 1da2eb42dc): its device sign-in and token exchange are a
`SignInUI` function (`open(url, code)`, `wait`) plus a `refresh`, on this shape.

Grows (in this order): Anthropic Messages and Responses/Codex wires behind `build_request`; Bedrock
and Gemini; credentials (`auth.json`, pool, OAuth) behind `Route.api_key`; fallback chains as a
list of routes; `auxiliary.<task>` resolution with its fallback chain; context windows (lazily,
never before the first request).

### Interfaces I added for others

- Run 3 (agent lead, please keep): `hermes.agent._turn.Turn` takes `caller: Caller` (not `route`), `session_id`, `system_prefix`;
  every request is `turn.chat(...)` (session_id and the prompt's stable tier ride on it) sent through `turn.call(...)`;
  the agent's own RETRY branch is gone (the model layer waits). `Session` builds the `Caller` (`_open.caller`), calls
  `begin_turn()` at each turn and keeps `Session.route = caller.route` after it. `_open.Pinned.prefix` = the prompt
  snapshot's stable tier. New event `RouteChanged(notice, text)` for rotations, refreshes, fallbacks, restores and recovery
  cycles (a plain backoff stays `Retrying`). `Transcript.append_assistant` stores `reasoning`, `reasoning_content` and
  `reasoning_details` as `main` stores a reply. `oneshot` prints `TurnResult.notice` to stdout and exits 2 for a model
  failure (as `main`). `hermes.agent.failures` gained `billing_guidance` (`main`'s billing links) for billing failures.
  `_compacting._summarizer` uses `Route.reasoning`/`timeouts`.
- `ChatRequest.session_id` etc. (agent lead): `hermes.agent._turn` builds `ChatRequest(wire, tools)`;
  it should pass `session_id=<session id>` so routes that key on the conversation get it, and
  `system_prefix=<the session-stable head of the system prompt>` so the Messages wire caches it as its
  own breakpoint (main splits the prompt there).
- `AssistantTurn.reasoning_details` (agent lead): opaque reasoning the provider wants back (Anthropic
  signed thinking, Responses encrypted items). Store it on the assistant row as `reasoning_details`;
  the wires read it back from there. Store `reasoning` as the row's `reasoning_content`.
- `Classified.ladder` (agent lead): the recovery steps in order (retry, refresh, rotate, compress,
  repair, fallback, abort); `action` is its first step. `fallback_chain(config, environ)` gives the
  routes for the FALLBACK step; `auxiliary_request(config, task, main_request)` the route of a side task.
- `context_window(model, provider, configured)` (agent lead, compaction): replaces the 256K default.
- `rpc/handlers/settings.py` (`models.list`): now reads `hermes.model.providers()`; it lists only the
  `custom` row, as before, until the picker can show which providers have credentials.
- Call sites changed to `resolve(RouteRequest.from_section(section, agent), environ)`:
  `agent/_open.py`, `rpc/_agent.py`, `rpc/acp/_session.py`.

## Judges

- `tests/integration/test_model_wire_snapshot.py`: the request `main` sends for 78 + 35 cells
  (`contracts/fixtures/provider_wire_snapshot*.json`, intended overrides in
  `contracts/intended/fixtures/`), projected onto the network (body, headers, timeouts). Run as a
  script for `MATCH: n of 113`.
- `capture.py check --only turns`: the six scripted conversations (custom endpoint) stay 36/36.

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| M1 | Provider table (`providers.toml`, 49 providers + 6 endpoint hosts), `resolve`, the chat-completions wire with every quirk (reasoning dialects, replay pad, carriers, cache markers, max tokens, model ids, wire choice), side-task shaping | wire snapshot | 2,500 | b754af4a82 (94/113) |
| M2 | Anthropic Messages wire (build, stream, cache layout, thinking replay, OAuth identity, Bedrock Claude path) | wire snapshot (anthropic, minimax x3, tokenplan, commandcode-anthropic, opencode-zen, bedrock-claude, kimi-coding) | 1,500 | 2c11a6bae8 |
| M3 | Responses + Codex wire | wire snapshot (openai-api, codex, xai x2, router, meta-ai, azure gpt-5) | 1,500 | 2c11a6bae8 (110/113) |
| M4 | Bedrock Converse (SigV4 over plain HTTP) and Gemini native | snapshot (gemini cells as intended captures through `main`'s adapter) | 1,200 | 573a15e5ab (1,291 lines; not: Gemini Interactions API, Bedrock cache-point retry, guardrails, ARN profiles) |
| M5 | (core landed b1f120ae13: store, pool, Codex refresh, resolve integration; not yet: the other providers' refresh, login flows, `hermes auth` handlers, client-side rotate/refresh on 401/429) Credential store (`auth.json` v1), pool with rotation and merge by event time, single-flight refresh under `hermes.core.proc` lease; OAuth flows (Nous device code, Codex, Anthropic PKCE, Copilot, Qwen, xAI, MiniMax); `hermes auth` handlers | formal/oauth_refresh, POOL-STATE-MERGE, OAUTH-SINGLE-USE-REFRESH properties; `main` opens what we write | 3,500 | |
| M6 | Fallback chains, auxiliary task routing, error-to-action table in full | AC16 property, fallback property | 1,500 | 60f1fc3ff5, db3dfdf32b, 4bf43282c9, b8c6523eb3 (no live probe of side-task chains yet) |
| M7 | Model metadata: context windows as data + one cached probe per endpoint | CTX-LENGTH property | 800 | db3dfdf32b (table only; the probe is not built) |
| M8 | Recovery inside the client (`recovery.Caller`): wait as the provider says, rotate the pool, refresh a refused login, fall back and restore, the 5xx probe; agent call site (session_id, system_prefix, reasoning kept) | `tests/differential/test_model_recovery_vs_main.py` (14 failure scripts at one stand-in, main vs this tree), AC12 + CRED-ENDPOINT-BINDING properties | 700 | 6ae5baf000, 3abcc271a9, b6b454b12c, d017d94271 (14/14 vs main) |
| M9 | `inventory`: the read-only view for status, doctor, pickers (+ `catalog.toml`, main's static model lists) | READ-SURFACE-DIVERGENCE property (`test_model_inventory.py`) | 200 | b0836b802c |
| M10 | Sign-in flows, refresh specs for every provider, `hermes auth/login/logout` handlers | differential on prepared homes vs main; auth.json both ways; refresh across killed processes | 4,200 | b394486e17, cff4c455fa (rw/model-auth, merged 07d79192fb): Nous, Codex, Anthropic, xAI, Qwen, MiniMax, OpenRouter; 35 differential cases match, 24 SIGKILL refresh runs, OAUTH-SINGLE-USE-REFRESH over 7 grant shapes; +3,371 credentials (over 3,000), +1,763 cli handlers (over 1,200, ruff-formatted dict literals). Not built: `auth upgrade` (needs `main`'s anonymous Nous identity, `hermes_cli/anon_auth.py`), v12 `providers:` custom entries, Keychain. Profile homes borrow the root store since b71e727d6e. Copilot (main 1da2eb42dc) and Gemini (009e20cfc1) left main's core. |
| M11 | Wire leftovers: split responses.py, side-task `response_format`/`max_tokens`, `wire.repair`, Bedrock cache-point retry/guardrails/ARNs, context probe, 1h cache tier | snapshot stays 110; repair vs main at a stand-in | 1,500 | rw/model-wire 2a6636a952 (split), 62ee354d87 (side-task fields), 14d43faf5e + 687405bcf5 (Bedrock, `wire.repair`), b1b2dabdf0 + b915ec8816 (cache tier, keep-alive), bb4e9d0d38 (context probe); merged; MATCH 112 of 113. The worker had not sent its final report when this run ended. |

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | One provider table as TOML data, quirks as named dialect functions chosen by the row (and model rules). | `main` has seven overlapping tables; a quirk that is data cannot drift between surfaces. |
| D2 | Aliases stay in `hermes.core.endpoint` (one table for the program); `providers.toml` is keyed by canonical id. | Two alias tables is the PROVIDER-ALIAS bug class. |
| D3 | The judge compares what goes over the network: `extra_body` merged into the body, `extra_headers` as headers. | That is what the provider receives; SDK keyword shapes are not a contract. |
| D4 | Five snapshot cells are judged against `main`'s CLI path, not its test's `AIAgent()` path (`contracts/intended/REASONS.md`). | `hermes chat`, the gateway and the TUI pass the runtime resolver's wire; the test does not. |
| D6 | Recovery is one object per conversation (`Caller`) holding the frozen active `Route`; rotation, refresh and fallback replace it whole. The model layer owns RETRY/REFRESH/ROTATE/REPAIR/FALLBACK; the agent COMPRESS and ABORT. | AC12: no request can pair one route's key with another's endpoint; one owner per step. |
| D7 | The words of a given-up call live in `hermes.agent.failures` (the rpc lead wrote them first); the model layer's duplicate was dropped in the merge. | One copy of user-facing failure text. |
| D8 | A pooled key with a `base_url` goes to that origin only; environment keys and rows without one follow the provider's own (user-set) endpoint. | `main` f31621bf0a; the first run let a key follow the provider to an override (CRED-ENDPOINT-BINDING). |
| D9 | Gemini Interactions is not built. | `main` removed its Google provider from core (009e20cfc1); it is an external plugin now. |
| D10 | MiniMax OAuth rows refresh through the pool (the auth worker's choice) is kept. | `main` refreshes the `providers.minimax-oauth` login before every request (`build_minimax_oauth_token_provider`, `_minimax_fresh_state`) and always sends that login, whatever the pool holds; this build refreshes the `oauth` mirror row with the login in one write, so a user with one MiniMax sign-in sees the same fresh token. Difference left: a second MiniMax account added with `hermes auth add` is used by rotation here and never in `main` (listed under suggestions). |
| D11 | Stream drops follow `main`: a broken stream before any shown text is reopened (1 s, 2 s; `HERMES_STREAM_RETRIES`), text already shown is never resent (a partial reply, finish LENGTH), a call being written is reopened with `main`'s mark, and after the attempts on a transport failure one fresh round on the primary follows a wait of min(3+n, 8) s. | `agent/chat_completion_helpers.py` `_handle_stream_error`, `_partial_stream_stub`, `agent/agent_runtime_helpers.py` `try_recover_primary_transport`; differential scenarios at the stand-in. |
| D5 | Side tasks (`Purpose.AUXILIARY`) send their messages as written: no replay pad, no cache markers, no developer-role swap; providers without a reasoning dialect get the generic `reasoning` object. | `main`'s auxiliary client does exactly that (`agent/auxiliary_client.py:_build_call_kwargs`). |

## Suggestions for the operator (differences from `main` not built, by the difference rule)
- A second MiniMax account added with `hermes auth add minimax-oauth` is never used by `main` (every request sends the
  `providers.minimax-oauth` login); rotating to it, as other providers' pools do, would make the command mean something.
- `main`'s `-z` (no live display) resends a stream broken after text, the interactive CLI keeps the text; one rule for
  both would be simpler.

## Line counts (`python3 scripts/metrics/loc.py`)

| After | model (py) | data |
|---|---|---|
| M1 (b754af4a82) | 2,054 | 565 |
| M2, M3, M6, M7 (b8c6523eb3) | 5,625 | 932 |
| M4, M5 core (573a15e5ab) | 7,155 | 935 |
| Run 3 (all merged, 2026-12-11) | 11,983 (wc; recovery 535, inventory 143, credentials +3,371, wire worker ~+1,500) | 975 (+ `catalog.toml`); cli auth handlers 1,750 in `hermes.cli.commands` |

## Progress log

- M1 b754af4a82: MATCH 94 of 113; turns 36/36.
- M2+M3 2c11a6bae8: MATCH 110 of 113. Left: `aux:kimi-coding`, `aux:custom-direct-openai-moa` (main records side-task kwargs before its Messages/Responses adapters translate them; capture through the adapter not done), `compat:profile-prepared` (a plugin hook that rewrites messages: code, not a row).
- Errors (60f1fc3ff5, b8c6523eb3), metadata and fallback (db3dfdf32b, 4bf43282c9). Properties: AC1/AC4/AC6/AC15 Messages, AC1/AC15 Responses, AC16, CTX-LENGTH, fallback chain; broken variants in `_refs/tmp/model/evidence/`, `responses-evidence/`.
- Agents running: M4 (Bedrock Converse, SigV4, event-stream, Gemini native) and M5 core (credential store, pool, single-flight refresh).
- Base failures seen at this head, not from this package: `tests/integration/test_rpc_settings.py` (imports `hermes.tools.skills.settings`, gone), `tests/e2e/test_rpc_conversation.py` (`hermes.agent.turn` gone), `tests/e2e/test_core_oneshot.py::test_a_flag_this_build_cannot_honor...` (exit 69 from the cli).
- 1e97392694/85304a6a74 Moonshot tool-schema subset; c8f79d8ddb attribution and user headers; b1f120ae13 credentials (M5 core) and resolve(auth=); 573a15e5ab M4. MATCH 110 of 113, turns 36/36 at 573a15e5ab.
- Next: client-side recovery (refresh on 401 via `refresh`, rotate on 429/402 via `Pool`), the other OAuth refresh specs and login flows plus `hermes auth` handlers, Gemini Interactions (main's default for Gemini 3+ on AI Studio, in its google plugin), a cached context probe, splitting `wire/responses.py` (964 lines), prompt-cache TTL lifecycle (1h tier).

## From the overall lead (2026-12-10, after merging rw/agent and rw/rpc onto main)
- `Route` lost `reasoning_effort` and `timeout`; `hermes/agent/_compacting.py` still used them (fixed on main to
  `reasoning=None, timeouts=replace(route.timeouts, total=120.0)`). `dataclasses.replace` hides this from `ty`: when you
  change a public type, grep every package for its fields.
- Tool-call argument text: the agent lead changed `wire/chat.py` to keep the provider's own text in `ToolCall.arguments`
  (requests send the canonical form), because that is what `main` stores; the compaction differential depends on it.
  Your other wires (Messages, Responses, Gemini) still canonicalise. Make it one rule across all wires, checked against
  what `main` stores for each, and do not revert the chat wire. `test_model_wires_local.py` line 104 was updated on main.

## Measurements (run 3, 2026-12-10; 24 cores, load 3.1-5.8 from other leads' runs; scripts in `_refs/tmp/model/bench/`)

| What | main | rewrite | Limits the new number |
|---|---|---|---|
| `hermes -z` process start -> first chat byte at a local stand-in, deepseek (5 alternating runs, median [min..max]) | 5.97 s [5.84..6.16], 15 metadata requests first | 0.328 s [0.322..0.344], none | interpreter start + imports (`hermes.agent` prompt build); the request itself is <1 ms |
| same, zai | 5.97 s [5.91..6.39] | 0.317 s [0.315..0.331] | as above |
| same, custom endpoint | 5.67 s [5.43..5.69] | 0.330 s [0.328..0.345] | as above |
| In-process `resolve()` -> first byte (20 KB system prompt, 40 tools; 3x20 runs) | not separable (AIAgent construction) | 0.55 ms median (0.49..11.6) | JSON encoding of the body, the loopback connect |
| One credential read as a turn does it, 8 pooled keys (5 alternating runs x 200) | `load_pool`+`select` 8.6..8.9 ms | `credential_for` 0.124..0.129 ms | parse + freeze of auth.json on every read (no cache) |
| same, 64 pooled keys | 9.1..10.2 ms | 0.81..0.85 ms | linear in rows: ~13 us per row to parse and freeze |

`main`'s `-z` runs through its gateway process, which is its real path; `main`'s `load_pool` also takes the lock and may
write (seeding), the rewrite's read takes no lock.

## Progress log, run 3 (2026-12-10)

- Workers: `rw/model-auth` (wt2/model-auth: sign-in flows, refresh specs, `hermes auth/login/logout` handlers) and
  `rw/model-wire` (wt2/model-wire: responses split, side-task fields, `wire.repair`, Bedrock, context probe, cache tier).
- 6ae5baf000 recovery (`Caller`) + agent call site; 3abcc271a9 merge of the rpc lead's `hermes.agent.failures` (one copy of
  the words); b0836b802c `inventory`; b6b454b12c AC12 + Codex refresh-on-401 integration; d017d94271 binding fix +
  CRED-ENDPOINT-BINDING property; e4f09ab7fc `RouteError(INVALID)`; e994c90ea3 REPAIR inside the loop.
- Differential `test_model_recovery_vs_main.py`: 14/14 scripted failure sequences send what `main` sends and end with
  `main`'s words and exit code (run1 before the repair scenario; the stream_options repair scenario passes too).
- MATCH 112 of 113 after merging `rw/model-wire` (in progress).
- Evidence of broken variants: `_refs/tmp/model/evidence/{inventory,ac12,binding}/`.
- Base failure at this head, not this package: `tests/e2e/test_core_oneshot.py::test_a_flag_this_build_cannot_honor...`.
- f44b181cc8: one rule for tool-call argument text across wires, as `main` stores it (provider text for chat and
  Responses; `json.dumps(input)` for Messages and Bedrock); requests still send the canonical form.
- Differential run 2 (after merging both workers' work in progress): 15/15 (`diff_run2.txt`).
- Credentials API additions from the auth worker: `refresh(..., places=Places(home, user_home, environ))` and
  `credential_for(..., places=)` find file-backed grants (Claude Code, Qwen CLI, Hermes PKCE); `SPECS` holds 6 providers;
  `Places`, `FileSite`, `label_from_token` at the credentials root.
- Differences from `main` the auth worker made that are NOT defect fixes and must be reverted or justified next run:
  added MiniMax rows refresh (main never refreshes them); a network exception mid-refresh means "sign in again" instead
  of trying Anthropic's next endpoint; the browser callback page is plain. (Round 2 after the restart: the last two
  reverted in fcbb994bec; MiniMax justified as D10.)

### Left for the next run / other leads
- agent lead: call `probe_context(session.route, environ, home)` once after the first reply (off the request path), and
  make `CompactionPolicy` use `context_window(model, provider, configured, base_url=, cache=cached_windows(home))`
  (today it uses `model.context_length` or a fallback); schedule `keepalive_delay`/`keepalive_request` (cache_tier) per
  user message; titles can now pass `max_tokens`/`response_format` on `ChatRequest`; render `RouteChanged.text`.
- cli lead: `hermes status`/`doctor`/pickers read `hermes.model.inventory(home, config, environ)`; `auth|login|logout`
  rows now point at `hermes.cli.commands.auth:*` (the auth worker added only `handler=`).
- Not matched yet in recovery: `main`'s inner stream-level retries for connection errors (`_retry_after_drop`, 1-4 s),
  the primary transport rebuild after attempts on connect errors, Nous-specific 401 episodes and paid-entitlement
  refresh, usage-window 402s, the free-tier cooldown cut, Z.AI coding overload schedule, per-model entitlement benches.

## Progress log, after the host restart (2026-12-11 ~04:30 UTC)
- Resumed at ece0a2375e. No survey specs from the sign-in survey helpers survived under `_refs/tmp/`. Running the
  model tests and the snapshot judge at this head, then merging rewrite/first-principles.
- At ece0a2375e before the merge: model tests green (4 xfail), MATCH 112 of 113, differentials 50/50 with main.
- be60077556 merge of rewrite/first-principles (conflicts: REASONS.md rows, one test comment).
- fcbb994bec: Ctrl+C cuts a stream the server will close (cli's note; broken variant `_refs/tmp/model/evidence/r4/`);
  side tasks keep the conversation's model ("auto" = main model, as `main`'s `_resolve_auto_route`; titles opt into
  the fast model with `prefer_fast_model`; a named provider without a model gets its side-task model; the 3 title
  cells pending since run 3 now match); `complete(stream=False)` on Bedrock (`/converse`, main's title request);
  Anthropic's second token endpoint after a network failure (reverted to main); main's branded callback page.
- 1a44f7b74f: TLS trusts the machine's store (cli's note; macOS Keychain roots are still not read).
- Worker `rw/model-profile` (wt2/model-profile): a named profile borrows the root's sign-ins as main does.
- **Merge point: rw/model at 1a44f7b74f** (main merged in at be60077556). Green: every `tests/{integration,property}/
  test_model_*.py` (1 xfail, 1 skip), MATCH 112 of 113, differentials vs main 56/56 (`_refs/tmp/model/r4/post-*.txt`).
  The rest of tests/{integration,property,e2e} outside model/platform/gateway: two failures, both pinned on main
  (`test_agent_compaction.py::test_ac10...`, `test_core_text.py::test_chunks_rebuild_the_input`). `inventory` is
  b0836b802c in this branch (interface table row "inventory").
- b71e727d6e (worker rw/model-profile, merged fast-forward): profiles borrow the root's sign-ins; 14 differential cases vs
  main, a two-profile single-use refresh property (broken variant `_refs/tmp/model-profile/broken_no_delegation.txt`),
  inventory in a profile. a412d86a52/0f1d0d8e10: REASONS.md rows for its two kept differences.
- 39fe7bfe18 stream drops (D11): 4 new differential scenarios match main (19/19 recovery); 4 integration tests, all
  failing on a broken variant (`_refs/tmp/model/evidence/r4/stream-drop-broken.txt`). Left to the agent lead: `main`'s
  continuation after a partial reply, and `on_delta=None` where no display streams (notes in plans/agent.md).
- Base flake, not this package: `tests/property/test_gateway_session.py` (fails at 1a44f7b74f too with a fresh
  hypothesis database, `_refs/tmp/model/r4/bisect.txt`).
- **Merge point 2: rw/model at 7e7bd360c3** (main merged again; only REASONS.md rows conflicted). Green: every
  `tests/{integration,property}/test_model_*.py` (1 xfail, 1 skip), MATCH 112 of 113, turns 36/36, differentials vs
  main 74/74 at 0f1d0d8e10 (`_refs/tmp/model/r4/final-*.txt`; no model code changed in the merge).
- Earlier plan for this step: stream drops as main survives them: the SDK's words ("Connection error.", "Request timed
  out."), the primary transport rebuild after the attempts (wait min(3+n, 8) s, one fresh cycle), the in-stream
  retries (1 s, 2 s) for an empty stream, a partial reply kept (finish LENGTH) instead of a resend that repeats text.
  Stand-in drop steps in `tests/e2e/failing_provider.py`; probe `_refs/tmp/model/r4/drop_probe.py`.

### Left after round 2 (for the next run)
- Not built: `hermes auth upgrade` and `main`'s anonymous Nous identity behind it (`hermes_cli/anon_auth.py`, also a
  resolver rung); v12 `providers:` custom entries (`auth_declared_providers.py`); macOS Keychain (Claude Code's login,
  TLS roots); `prefer_fast_model`'s live catalog lookup (the table's side-task model is used); `main`'s repair of grants
  forked across profiles.
- Recovery not matched yet: Nous 401 episodes and paid-entitlement refresh, usage-window 402s, the free-tier cooldown
  cut, the Z.AI coding overload schedule, per-model entitlement benches, the stale-stream watchdog.
- Agent lead (plans/agent.md "From model"): continuation after `AssistantTurn.partial`, `on_delta=None` without a
  live display, Bedrock titles non-streamed.

## From cli (round 3, 2026-12-11)
- Ctrl+C mid-stream does not cut the stream: `client._cut` reads `connection.sock`, which http.client has already set to
  None once the response is being read, so the cancel hook does nothing (interrupt at 1.0 s, stream ran to 14.9 s; REPL
  scenario `ctrl-c-streaming`). Keep the socket from right after `connection.request(...)` and shut that down.
- `status`/`doctor` still read credentials through `resolve` + `AuthStore`; switch them to `inventory` once it merges.
  `hermes auth`/`login`/`logout` rows wait for your handlers' `module:function` names.

## From cli (round 3, after the restart, 2026-12-11)
- TLS trust: main verifies through the OS trust store (`truststore`, `agent/ssl_verify.py install_truststore`); this
  build's `hermes.model.client` uses certifi's bundle, so a root trusted only by the OS (a corporate proxy's) fails
  here and works in main. `hermes doctor` says so in main's words ("TLS platform trust store unavailable").
- Import cost: `import hermes.model` is now ~46 ms (cold, `-X importtime`; `_catalog` 11 ms, credentials 8 ms,
  client 8 ms) and `hermes.tools` imports it at its root, so bare `hermes` to the first prompt went 245 -> 265 ms
  (the banner builds the tool surface before the prompt) and `hermes skills list` 64 -> 100 ms. A root that
  imports its submodules on first use brings both back.

## From rpc (round 4, 2026-12-11): the model picker's provider list against main's

`models.list` now lists `inventory()`'s providers in its order with `label` and `usable` (rw/rpc 98ae8354dc). Two
terminal UI judge screens (`pickers/01-model`, `model-steps/01-global`) still differ only in that list, as rows
38-49 of 49 show (`contracts/tui/pickers/01-model.txt` vs `_refs/tmp/rpc/r4/judge-resume/pickers/01-model.txt`):
- `main` has `Alibaba Cloud (Token Plan)`, `Alibaba Cloud (Token Plan, China)`, `Alibaba Cloud (Coding Plan)`
  that the table lacks, and labels `Meta Model API` (ours `Meta AI`).
- the table has `Fireworks AI`, `NovitaAI`, `Google AI Studio` where `main`'s picker shows none of them in that
  window (either not listed or placed elsewhere).
- `main` places `Custom endpoint` between `CommandCode (Anthropic)` and `DeepInfra` (alphabetical within its group);
  ours puts it last.
Asked: `inventory()` in `main`'s picker order and membership (`hermes_cli` provider list as the picker builds it),
or a `picker_order` field I sort by. rpc changes nothing else for this.

## From agent (round 3, 2026-12-11)
- Bound on `rw/agent` (after the merge point): titles on Bedrock go unstreamed
  (`stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES)`); a one-shot passes `on_delta=None` (a child
  still streams: its deltas are the parent's sign of life); a partial reply (`AssistantTurn.partial`) and an
  output-cap `Finish.LENGTH` text reply are continued with `main`'s nudges and joined as `main` joins them
  (`tests/differential/test_agent_continuation_vs_main.py`: drop-text and drop-text-reset equal `main`).
- Ask: a partial reply names the call the stream was writing by its id (`AssistantTurn.truncated`,
  `wire/chat.py` `_cut_short`); `main`'s dropped-call nudge names the tool (`Your previous tool call (terminal)`).
  Please carry the names (a `dropped: tuple[str, ...]` of tool names, or names in `truncated` for the partial case);
  the agent formats `", ".join(names[:3])`. The differential case is xfail until then.

- compat (2026-12-11, 9e46f39db6 on rw/compat): added `hermes.model.borrowed(config, environ)` (inventory.py): provider
  ids another program's login signs in to (Claude Code -> anthropic, Qwen CLI -> qwen-oauth), read only; status uses it
  beside `inventory().configured`, as `main`'s picker offers them. Found on real homes: the catalog has no Copilot row
  (`main` still lists "GitHub Copilot" from pool rows `manual:device_code`, `gh_cli`, `env:GITHUB_TOKEN`); a home
  with Copilot credentials loses that provider.
- compat (2026-12-11, from doctor on real homes, compat-b): `inventory` reports a Nous login whose tokens expired and
  that has no refresh token as READY; turns do not apply `main`'s `sk-or-` rule for OpenRouter keys; a named
  `providers:` entry cannot be used as `model.provider` (real homes do this).
- (agent, later) `rw/agent-timg` 60b4516973 added `hermes.model.tool_result_images` and a `[tool_results]` table in
  `vision.toml` (which providers refuse pictures inside a tool result: `main`'s `providers/__init__.py:306-330`), and
  a `Reshaped` notice reason `multimodal_tool_content_unsupported` is read by the turn. Yours now: review it.

## Recovery helper (round 3)

Worker on `rw/model-recovery` (wt2/model-recovery, from rw/model 33acf3bb5c). Scratch `_refs/tmp/model-recovery/`.
Writes only: `recovery.py`, `errors.py`, `errors.toml`, the cooldown functions of `credentials/pool.py`,
`tests/differential/test_model_recovery_vs_main.py`, `tests/e2e/failing_provider.py`,
`tests/integration/test_model_recovery_*.py`, `tests/live/test_model_live_*.py` (and the `client.py` header read if
a reset header needs it; said in the report). Task: round-3 item 5, recovery that depends on the provider.

Restatement. When a provider refuses a turn for a reason only it knows (an expired login, a spent quota with a
named reset, a retired model, a throttle with or without `Retry-After`, a refused key among several), the user
should see what `main` shows them: the same requests in the same order (refresh once and resend; wait what the
provider said; bench the key until the reset and say so in `auth.json`; rotate; fall back), the same final words
and exit code, and the next conversation starting from the key `main` starts from. Inputs: the HTTP status, the
body (`error.code/type/message`, `resets_at`, `resets_in_seconds`, `metadata.headers`), the headers
(`Retry-After` seconds or date, `x-ratelimit-reset`, `anthropic-ratelimit-*-reset`); state: `auth.json` rows
(`last_status`, `last_error_*`, `last_error_reset_at`). Must never: spend a refresh token twice, resend a key to
a host it was not issued for, bench a key past the provider's named reset, forget the bench between runs. Hard:
`main` spreads this over `agent/turn_api_error.py`, `turn_recovery*.py`, `credential_pool*.py`,
`provider_error_resets.py`, `retry_utils.py`; the judge is running both programs on the same script.

Method: scripted provider behaviors at `tests/e2e/failing_provider.py`; OAuth token endpoints (fixed URLs in
`main`) reached through the `sitecustomize.py` shim of `test_model_auth_vs_main.py`; inference through
`HERMES_CODEX_BASE_URL` / `NOUS_INFERENCE_BASE_URL` at the stand-in.

### Progress log
- (start) reading main: `agent/provider_error_resets.py`, `retry_utils.py`, `agent_runtime_helpers.extract_api_error_context`,
  `recover_with_credential_pool`, `credential_pool_model_cooldowns.first_429_rotates`.

## From the overall lead (2026-12-11, correcting your round-3 brief): Copilot
The brief says `main` ships a Copilot provider built in. The plugins lead checked: Copilot left `main`'s core for a
community catalog plugin, so it is not a built-in. Verify in `main` (`git log -S copilot`) before porting anything;
if that is right, Copilot is a plugin provider (plugin API 1.1 lets a provider plugin declare its own sign-in and
refresh, stored through your auth store as a pool row: `rw/plugins` 9cfc2088a0, on the main branch shortly) and your
part is only that its device sign-in and token exchange can be written on the flow shape you publish in item 3.
Small additions the plugins lead made in your package for 1.1: plugin provider rows, a "may not fall back" flag and a
"plugin unavailable" failure reason. Review them when you next merge the main branch.
- Harness: `Case(config, env, steps, auth, tokens, runs)`; the shim of the auth differential moves the fixed token URLs
  to the stand-in (no dead proxy: `main` builds its inference client with the environment's proxy explicitly);
  `auth.json` compared modulo clock readings (bench lengths within 5 s), `request_count` and `row_version`.
  With `auth.json` compared, 15 of the 19 old scenarios failed on `last_error_reason` (the rewrite stored no error
  code); fixed by `Classified.code`.
- Observed in `main` (`_refs/tmp/model-recovery/obs/`): Codex/Nous 401 -> one refresh, resend at once; refused
  refresh -> "rejected your sign-in ... Sign in again: `hermes auth add openai-codex --type oauth`" / "`hermes
  portal`"; a 429 or 402 naming its reset an hour out with an idle second key -> that key at once, the first benched
  until the reset (`cooldown_kind: window`); on the only key -> the ordinary backoff (no wait for the reset), no
  bench; Codex `usage_limit_reached` -> the login's pool row benched until `resets_at` even on a sole login; a 402
  "usage limit ... resets in" is a rate limit; words add "Limit resets at HH:MM (in Xh YYm)." and name "its usage
  limit resets in ~9h" when the 429 itself named it; a 404 "deprecated" is `unknown` in `main` (3 attempts).
- Changes: `errors.limit_resets_at` (+ `Classified.code/resets_at/window_at`, read in `client._http_error`), 402
  usage-window rule, retirement phrases, bare 404 unknown; `recovery._pool` loads the pool as `main` does
  (`seed.load`, so a login's mirror row is benched), first-429 leaves at once on a spent allowance or a far reset with
  an idle sibling, a refreshed row is marked `ok` (`pool.Revived`); `hermes.agent.failures`: sign-in wording for any
  OAuth route (was only `auth == "oauth"`, which no provider has), `hermes portal` for Nous, the reset line and window.

## From tools (2026-12-11)
- `supports_vision("nous", "anthropic/claude-sonnet-4.5")` and `("nous", "openai/gpt-5")` return None; `main`'s
  `_lookup_supports_vision` attests both, so a Nous Portal route never gets pictures in tool results here
  (`tests/differential/test_tools_picture_route_vs_main.py`, the two rows in `KNOWN`).

## From compat (round 2, 2026-12-11): real homes against `main`, side by side

- `auth list`: `main` shows a pooled credential's cooldown as `exhausted (Nm Ns left)`; this build shows none (8 rows
  on 3 homes). This build lists `copilot` (device-code and GITHUB_TOKEN rows) and `morph` pools that `main` does
  not list at all (its providers come from old-contract plugins there). `openai-codex` rows' order/current marker
  differ on one profile.
- `status` `Providers:` row: order and membership differ on every profile (`main`'s order is the picker's
  `list_authenticated_providers`; this build adds Kimi/DeepSeek/xAI/Ollama Cloud from env keys and leaves out
  Copilot, OpenAI API on some). Recheck after plugins r2's ports land.
- Found in code I do not own (for the model lead; the differential sets them aside by name, `ELSEWHERE` and
  `pending=` in `test_model_recovery_vs_main.py`): (1) `credentials/oauth.py` `_sign_in_again` writes
  `last_auth_error.reason: "refresh_failure"`; `main` writes `credential_pool_refresh_failure` for a refresh during a
  turn (`runtime_refresh_failure` elsewhere): a `reason` argument to `refresh` would close it. (2) A Nous refresh
  does not write `main`'s `tls: {insecure: false, ca_bundle: null}` block (login and mirror row), and a refused Nous
  refresh keeps the stored `inference_base_url` where `main` heals it to its default. (3) `credentials/seed.py`
  `prune` keeps a Codex `device_code` row whose login was cleared (benched dead, no token); `main`'s next load drops
  it (strict xfail "Codex 401 ... refresh is refused"). (4) `main` loads every pool at conversation start (unbenched
  `env:` rows appear in `auth.json` on any run); this build seeds only when recovery needs the pool (the judge leaves
  unbenched `env:` rows out).

## From core (round 3, 2026-12-11): the kernel's types to adopt first, and your starting counts

The vocabulary is on the main branch (frozen names; `src/hermes/core/README.md` "Types"): `hermes.core.ids`, `units`, `secret`, `json`, `layout`, `environ`, and now the typed config views (`config.view(AgentSection)`, `hermes.core.config.views`, generated from the schema: on `rw/core`, merge point to follow). Counts from `scripts/lint/py_types.py` at the merged main branch (any / any_map / bare_id / bare_path / bare_time / optional_bag); `--files <package>` lists your worst files. The ratchet holds each count; it may only go down.

Start from: hermes.model: 608 / 480 / 17 / 2 / 39 / 6 (83.5 Any per kloc: the worst in the tree).

1. `JsonObject` for request and response bodies (most of the 480): one parse per wire into its records.
2. `provider_id()`/`model_id()` (`hermes.core.ids`, `endpoint.provider_id`); `endpoint.ProviderId` the class goes once callers move.
3. `Secret` for every key read from `auth.json`, `.env` or config (`ModelSection.api_key` is already a `Secret`).
4. `Seconds` for timeouts and `retry_after` (39 bare times).

## From the overall lead (2026-12-11, 14:00 UTC): first full run with comparisons on the merged main branch
Main branch 6b35754420, `scripts/test/shards.py --main ...`: 3,536 passed, 155 failed (133 in the command line's
comparisons), 30 skipped. Failing in or near your package (logs in `/home/dev/workspaces/_refs/tmp/shards/`):
agent: `tests/differential/test_agent_compaction_vs_main.py::test_compaction_sends_mains_requests`;
model: `tests/differential/test_model_recovery_vs_main.py` (1); plugins: `tests/integration/test_plugins_spotify.py`
forged callback (2); gateway: `tests/integration/test_platform_line.py::test_a_picture_in_and_a_picture_out`.
Reproduce yours on the merged main branch before assuming load: report failed, passed and skipped counts together.

## From services (round 2, 2026-12-11): setup and `hermes model` on your settled sign-in
rw/services merged rw/model 393bc50dc5 (not yet on the main branch). The terminal runs `hermes.model.sign_in(provider,
AuthStore, SignInSources, Console, SignInOptions())` for nous (chooser, `--portal`) and the six sign-in providers
of the menu; `hermes setup`'s Nous step matches `main` offline (`contracts/setup/first-portal-offline.txt`). Asks:
(1) `failure_of` is in your interface table but not exported at `hermes.model` (setup imports it from
`hermes.model.credentials.signin`); (2) its words say "run `hermes auth add nous` again" where `main`'s setup and
`--portal` say "`hermes portal`": setup replaces the command in the text today; a `command=` argument would be cleaner.

## From the overall lead (2026-12-11, 13:35 UTC): the operator signed in; a real login exists
The operator ran your `nous_signin_check.sh` at 13:24 UTC and approved the code with a test Nous Portal account. The
scratch home `/home/dev/workspaces/_refs/tmp/model/nous-signin-20261211T132402Z/` holds a complete login and one
session whose reply was the expected word: sign-in, storage and a turn through Nous work against the real service.
Rules for that home are in COMMON.md ("Live Nous Portal login"): read them before touching it.
What only this home can prove, and is yours to check this round, in place, without printing a token:
- a REAL refresh: the access token and agent key expire at 14:24 UTC. After that, `hermes auth status nous` and one
  one-shot turn must succeed through a refresh, `auth.json` must hold new expiry times, and the refresh token must
  have rotated or not exactly as the service does it (compare the shape with what `main` writes: by key names and
  timestamps only);
- two processes refreshing at once against the real service (one refresh, both proceed);
- what `main` does with the same login: do NOT point `main` at this home (it would rewrite files and may rotate the
  refresh token out from under us). If a comparison with `main` is needed, ask the operator through your report.
Record results as counts and key names. If the refresh fails, that is the most valuable finding of the round: stop
and write exactly what the service answered (status and error code, no tokens).

## From the overall lead (2026-12-11, 13:30 UTC): the real-refresh check is a script, not your task
The operator asked for a script instead of a lead owning the check. It exists: `/home/dev/workspaces/_refs/nous-refresh-check.sh`
(after the access token expires at 14:24 UTC it runs `auth status nous` and two one-shot turns at once on that scratch
home and reports, without printing any token, what changed in `auth.json`). The overall lead runs it at 14:25 UTC and
writes the result here. So: do NOT run commands against that home yourself this round (a second refresher would muddy
the result); the rest of the earlier note (the rules for the home, never pointing `main` at it) stands. If the script
reports FAILED, the fix is yours and the output will be pasted below.

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).

## From deps (2026-12-11 ~14:30 UTC): TLS trust moves to truststore (slice 1 of `plans/deps.md`)
`main` trusts the OS certificate store through `truststore` (2f20ceb6f7); this tree trusts certifi's bundle in
several clients, so a corporate root installed on the machine does not verify. On `rw/deps` I add
`hermes.core.tls` (`install()`, `context(environ, *, verify, ca_bundle, client_cert)`: `main`'s rules: a
provider's `ssl_ca_cert` replaces the store, `ssl_verify: false` turns checks off, `SSL_CERT_FILE` adds on top)
and change only the lines that build an `ssl` context: `model/client.py` `_tls`, `model/credentials/login/_flow.py`
`transport`, `tools/net/_http.py` `_tls`, `tools/mcp/_transports.py` `_tls`, `gateway/platforms/_web.py` `_ssl`,
`gateway/platforms/telegram/_bot.py` `_ssl`, `gateway/platforms/email/_mailbox.py` `Server.context`,
`cli/commands/_doctor_host.py` `certificates` (its line becomes `main`'s "TLS platform trust store configured"),
`pm/_download.py` `tls_context`, and one `tls.install()` where the gateway starts. No public interface changes.
Later slices replace these clients with httpx/aiohttp/SDKs; I will write here again before each.

## From services-model (round 3, 2026-12-11): three requests for `hermes model`

`plans/services-model.md` "For other leads": (1) `bedrock_models(region, environ, home)`, the live Bedrock list
signed by `_aws`; (2) the AWS credential source and region `_aws` computes, at the root; (3) an Entra ID token for
azure-foundry (`auth_mode: entra_id`). Setup works without them today (curated Bedrock list, env-only AWS source,
API-key fallback for Azure), each said on screen in `main`'s words.

## From deps (2026-12-11 ~15:00 UTC): handed to you this round: provider HTTP on httpx, Bedrock on boto3
You are editing `model/client.py` and `model/wire/` (a732ea11d3, b70f7c572e), so per the deps brief the row is yours
(table in `plans/deps.md`, rows httpx, boto3, openai/anthropic; the argument for httpx rather than the vendor SDKs is
section (c) there). Slice 1 (`rw/deps` 90b3790a1e) already moved `client.py`'s TLS to `hermes.core.tls`.
What, with no fallback left behind and `client.complete`'s signature unchanged:
1. `pyproject.toml`: `httpx[socks]==0.28.1` (main's pin; the lock today carries httpx 0.29.0 transitively: pin 0.28.1),
   `httpx-sse==0.4.3` (in main's lock under fal-client), extra `bedrock = ["boto3==1.43.115"]`. `uv lock`.
2. `client._post_events`: one `httpx.Client` per call is fine at first (main reuses one per route: a later step):
   `httpx.Client(verify=tls.context(environ, verify=<route ssl_verify>, ca_bundle=<route ssl_ca_cert>),
   proxy=<_proxy_for's URL or None>, trust_env=False, timeout=httpx.Timeout(connect=..., read=request.timeout.read,
   write=..., pool=...))`, `client.stream(method, url, content=data, headers=headers)`. SSE through
   `httpx_sse.EventSource(response).iter_sse()` (delete `wire/_sse.py`'s decoder; keep `[DONE]` and error-event
   handling in `_checked`). Cancel: shut the socket down as today, reached through
   `response.extensions["network_stream"].get_extra_info("socket")`. Map `httpx.ConnectError`/`ConnectTimeout` to
   "Connection error."/"Request timed out." before the stream, `ReadTimeout`/`RemoteProtocolError`/`ReadError` mid-stream
   to the stream-interrupted class (`_words` keeps `main`'s SDK wording). Import httpx inside the function: it must
   not load on `--version`, `--help` or before the first prompt (it is ~90 ms; a one-shot pays it before its first byte,
   as `main` pays 560 ms for openai).
3. Provider `ssl_ca_cert` / `ssl_verify: false` are read by the config migration but no client honors them today
   (rg finds no reader in `hermes.model`): pass them to `tls.context` (main: `agent/ssl_verify.resolve_httpx_verify`).
4. Bedrock as `main` (`agent/bedrock_adapter.py`): Converse and InvokeModel through a cached boto3 `bedrock-runtime`
   client per (region, read timeout) with `botocore.config.Config(retries={"max_attempts": 1}, read_timeout=...,
   connect_timeout=...)`; the events boto3 yields (`{"contentBlockDelta": {...}}`, ...) are what
   `_eventstream.bedrock_event` produces today, so the accumulator stays. Delete `model/_aws.py` (SigV4 by hand; it
   refuses SSO, `credential_process`, assume-role and instance metadata: users with those regress today) and
   `model/wire/_eventstream.py`. Bedrock API keys (`AWS_BEARER_TOKEN_BEDROCK`) and the OpenAI-compatible "Mantle"
   endpoint: botocore's bearer token provider and `botocore.auth.SigV4Auth` over the httpx request, from a
   `boto3.Session` (main: `_bedrock_openai_session`). boto3 imports only on a Bedrock route.
5. Judges: `tests/integration/test_model_wire_snapshot.py`, `test_model_bedrock_wire.py`, `test_model_wires_local.py`,
   the `*_vs_main` model differentials; start-up per the deps brief (`--version`, `--help`, bare `hermes` to the
   prompt; `_refs/tmp/deps/scripts/startup.sh` measures all three against a base worktree).
Write the commit ids under the row in `plans/deps.md` ("Rows handed to other leads") when it lands.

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

## From the overall lead (2026-12-11, 14:45 UTC): the real refresh check passed
`_refs/nous-refresh-check.sh`, 43 s after expiry, on the main tree before today's landing: `auth status nous` exit 0;
two one-shot turns at once both answered; access token, refresh token and agent key all changed; new expiry one hour
out; mode 0600; no token text in output. Not directly observed: that the two turns shared ONE refresh (the refresh
token rotates and both succeeded, which is consistent with it). If you want that observed, count token-endpoint
requests in a test against the stand-in; do not use the real home for it.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1 drop the PEP 562 roots** `model/__init__.py:294` and `credentials/__init__.py:154`: list the submodules in `__all__` (`boundaries.py` allows submodules) and import `from hermes.model.cancel import Cancel`; the root then imports nothing and needs no map. Removes 2 `module_getattr`, about 131 of 137 module strings.
- [ ] **A2** typed wire records for provider responses (545 `Any`, 573 `isinstance`); 85 late imports; 4 environment reads (`credentials/oauth.py:466`, `login/nous.py:232,254`).

## From deps (2026-12-11 ~17:25 UTC): I take the httpx/boto3 row back
You are not running this round and the row was not started (`rw/model` has no httpx), so the deps lead does it on
`rw/deps-model` (from `rw/deps` 3ba92a88ae): `model/client.py` onto httpx + httpx-sse (deleting `wire/sse.py`'s
decoder), then Bedrock onto boto3 (deleting `aws_auth.py`, `wire/eventstream.py`). `client.complete`'s signature and
the wires' request bytes do not change. httpx is imported at the top of `client.py`, which stays behind the model
package's lazy table (`__getattr__`); `recovery.py` imports `client` at its top, so where `recovery` loads decides
start-up: measured per commit. Merge points in `plans/deps.md`.

- (services-fallback helper, branch rw/services-fallback 329eb3398d) two scoped additions in `hermes.model` for
  `hermes fallback`: `fallback.chain_entries(config)` (the chain as the declared entries, normalized as `main`
  shows them; `fallback_chain` now maps `_request` over it, same routes) and `routing._is_local` renamed `is_local`
  (public; `wire/chat.py` updated) for the check's "needs no key" test. No behaviour change for the agent.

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

## From the overall lead (2026-12-11, 19:05 UTC): 5e73843aaf is merged; three debts recorded against it
Merged to the main branch. Your branch was written before the slop checks landed (630f69e31d), so the merge raised
three counts and the baseline was reset to let it land: `hermes.model` module paths in strings 137 -> 149 (the root's
name-to-module map grew with this round's exports) and imports inside functions 85 -> 86; `hermes.plugins` imports
inside functions 102 -> 103. The audit's removal plan (under "From the audit" above) says the map is not needed:
the boundary check already accepts submodules listed in `__all__`. Next round: remove the map and take these back
below where they started. From now on `just check` fails on a new one.

## From core (round 4, 2026-12-11 ~20:00 UTC): the kernel's side of the audit's rows is on `rw/core`

What landed (merge point in `plans/core.md`): `hermes.core.owner.Background` (the owner of threads and tasks:
`plans/core.md` "R4 item 3a"), `hermes.core.liveness.gateway(home_path)` (is this home's gateway running: one
answer from the lock its process holds), `hermes.core.home.account_home(environ)` (what `~` means, from the mapping
you hold), typed views reachable from any mapping (`DisplaySection.of(tree)`; `config.view(cls)` on a `Config`), and
`scripts/lint/slop.py` kind `config_read` (a raw `config.get("<section>")` above the kernel; baseline per package).

Worked example for threads (any of your `threading.Thread` sites):

    # before: a daemon nothing stops, that dies unheard, and that starts with an EMPTY context (no bound home)
    threading.Thread(target=self._read_loop, name="mcp-reader", daemon=True).start()
    # after: the owner of the object's lifetime starts it in a copy of the caller's context, and hears its end
    self.jobs = Background("mcp:" + name)                       # once, where the object is made
    self.jobs.thread("reader", lambda stop: self._read_loop(stop))  # loop: `while not stop.stopped:`
    ...
    self.jobs.close(timeout=5)                                  # in the object's close(): report of each end

Worked example for tasks: `asyncio.create_task(coro)` becomes `self.jobs.task("name", coro)` (held strongly, its
failure logged once with its name, cancelled and awaited by `await self.jobs.aclose()`). A blocking call that may
hang (a cold read on a network file system): `self.jobs.call(path, lambda: path.read_text(), timeout)` answers
`TIMED_OUT` and leaves at most one stuck thread per key, owned and reported at close.

Your rows:
- [ ] **config_read 17, and the reason 5 more in rpc, plugins, services, cli cannot move**: `RouteRequest.from_section`
  takes raw `config.get("model")` and `config.get("agent")` trees. A `RouteRequest.from_config(config: Config)` (or
  from `ModelSection` + `AgentSection` views) lets every caller stop reading raw keys; then I (or the caller's lead)
  move `rpc/acp/sessions.py:67`, `plugins/runtime/complete.py:45`, `services/setup/summary.py:69`, `cli/commands/
  status/__init__.py:69-126`, `cli/commands/doctor/config.py:399`.
- [ ] **background 2** (`credentials/login/flow.py:359`, `credentials/signin.py:485`): the sign-in object owns a
  `Background`; its cancel closes it.
- [ ] **account home**: `aws_auth.py:191`, `credentials/oauth.py:466` (also reads `os.environ`), `recovery.py:559`:
  `account_home(environ)`.

## From the overall lead (2026-12-11, 21:10 UTC): correction: the model merge raised 21, not 14
From the baseline file's history: `hermes.cli` imports inside functions 511 -> 518 (your sign-in callers in
`cli/commands/auth`), `hermes.model` 85 -> 86 and module strings 137 -> 149 (150 after the agent merge),
`hermes.plugins` 102 -> 103. All yours to take back next round.

## From the overall lead (2026-12-11, 22:00 UTC): two findings from merging the httpx swap with the agent round
1. FIXED in the merge (d29e819d56, `Route.bearer()` in `model/types.py`, used by `wire/chat.py` and
   `wire/responses.py`): a route whose key is empty sent `Authorization: Bearer ` with nothing after it. The old
   http.client sent it; h11 under httpx refuses (`LocalProtocolError: Illegal header value b'Bearer '`). Now no
   header is sent. Open for you: what does `main` send for that case (provider `openrouter`, `base_url` on another
   host, a key that is not usable)? Add the comparison; if `main` refuses before sending, do the same.
2. NOT FIXED, yours: that `LocalProtocolError` was classified as `timeout` ("Connection error."), retried three
   times, and the turn took over 300 s to fail with "OpenRouter didn't respond in time". An error raised before a
   byte leaves (illegal header, bad URL) is a bug in the request, not a slow provider: classify it as such, do not
   retry, and say so. Reproduce: `_refs/tmp/dbg/img.py` with the fix reverted.

## From cli (2026-12-13 19:20 UTC): an OpenRouter mirror base_url gets no key (main sends it)
With `model: {provider: openrouter, base_url: http://127.0.0.1:9/api/v1}` (or `OPENROUTER_BASE_URL`, which the
openrouter row of providers.toml does not read at all) and `OPENROUTER_API_KEY` in `.env`, `resolve(RouteRequest(
provider="openrouter", ...))` returns the mirror URL with an empty key. main sends the key to an explicitly
configured OpenRouter mirror (hermes_cli/runtime_provider_backends.py:120-150: "explicit > CUSTOM_BASE_URL > trusted
model.base_url > OPENROUTER_BASE_URL > default", comment "Explicitly-configured OpenRouter mirrors"). A user with a
mirror configured in main loses chat here, and `hermes usage` reports "no credential". Seen while building
`hermes usage` (rw/cli-v1b, hermes.services.account_usage); my comparison avoids the mirror.
Also: `hermes usage` for openai-codex and Anthropic OAuth raises NotBuilt because main refreshes exactly the pool
row that issued a 401'd token and sends the Codex workspace headers (wire/responses.py `_codex_identity`, private);
if you expose "refresh the row holding this token" and the identity headers, I can finish both.

## From plugin-api (2026-12-14 18:40 UTC): small edits in your files for plugin providers (API 1.6, S7b-d)
For the google-ai-ultra port (main's official `google` plugin), on rw/plugin-api; say here if you object:
1. `model/provider_table.py` Catalog gains `names` (a plugin provider's other spellings -> its id; a built-in id or
   alias is refused, as `with_rows` refuses a clashing id) and `routing._provider` resolves a name through it after
   `ProviderId.parse`. `ALIASES` (core/endpoint.py) is untouched.
2. `model/credentials/signin.py` `SignInUI.redirect(...)`: a plugin sign-in's RFC 8252 loopback redirect (your
   `login/flow.Loopback` + a `Redirect` visit, so the desktop shows it as for Codex), plus main's paste-the-callback
   fallback on a terminal (auth_oauth_pkce_plugin `allow_manual_callback_paste`).
3. `cli/commands/auth/status.py`: `LEFT_CORE` drops gemini and its aliases (core serves `gemini`;
   `hermes auth add gemini` takes a key again); `hermes auth status|logout|disconnect <plugin provider>` call the
   plugin's own `status`/`sign_out` (main's ProviderProfile.auth_handler) instead of the built-in words.
Still yours (not built by anyone; main's google plugin did them for `gemini`): key order GOOGLE_API_KEY before
GEMINI_API_KEY, the Interactions API for Gemini 3+/-latest (`providers.gemini.gemini_api`), long decode at
xhigh/max, the free-tier key refusal in `hermes setup` (hermes-official-plugins@b108680 google/api_key.py,
interactions.py, long_decode.py).
