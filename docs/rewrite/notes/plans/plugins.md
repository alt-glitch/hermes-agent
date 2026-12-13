# Plan: plugins (the plugin host `hermes.plugins` and the author SDK `hermes_plugin`)

Lead id `plugins`. Worktree `/home/dev/workspaces/_refs/wt2/plugins`, branch `rw/plugins`, wrapper
`/home/dev/workspaces/_refs/wt2/plugins.sh`. Brief: `notes/briefs/fresh/plugins.md` (+ `FRESH.md`, `COMMON.md`).
Scratch: `/home/dev/workspaces/_refs/tmp/plugins/` (surveys: `survey-official.md`, `survey-host.md`).
A fresh agent resumes from this file plus `git log rw/plugins`.

I own `src/hermes/plugins/`, `sdk/python/` (the SDK distribution `hermes-plugin-sdk`, import name
`hermes_plugin`), top-level `plugins/` (ported plugins as worked examples), `docs/plugins/` (author guide,
API reference, porting guide), `tests/**/test_plugins_*.py`.

**Merge point (round 2): 9cfc2088a0** (rw/plugins; first was 4b01b6a224). The directsdk port makes every real profile's one-shot pass:
turn battery with the profile's own plugin provider kept (`homes.py --battery turn --keep-plugin-provider`) 14 of 14,
from 7 of 14 at a0db6b849f. Contracts at 9cfc2088a0: `--only cli,outputs,turns` MATCH 492 of 492.

# Round 2: an upgrading user's plugins work (started 2026-12-11)

Brief: the kickoff of round 2 (item numbers below are its items). Scratch `_refs/tmp/plugins/r2/`.
Homes are private: this plan names only plugins in the public official catalog (and hermes-tern, the
operator's own, already in the tree); counts otherwise.

## R2.1 What an upgrading user has (the table that orders the round)

`scripts/compat/plugins_table.py --fixtures _refs/hermes-homes --official _refs/repos/hermes-official-plugins`
(f2e24eda37; static read, nothing imported or run). 14 profiles with a config (15 dirs; one is empty). Before:

| Plugin | Kind | Official | Installed | Enabled | Depended on for (profiles) | Rewrite today |
|---|---|---|---|---|---|---|
| claude-subscription-directsdk-experimental | model-provider | yes | 9 | 9 | **model.provider 7**, fallback 2 | not loaded 9 |
| hermes-mobile-app-connector | platform+tools+hooks | yes | 14 | 14 | hooks 14 (push), tools 13, toolset 1 | not loaded 14 |
| weixin, qqbot | platform | yes | 4, 4 | 4, 3 | nothing configured | not loaded |
| advanced-delegation | standalone | yes | 3 | 3 | command/CLI/skill only | not loaded |
| spotify | standalone | yes | 3 | 3 | toolset 3 | not loaded |
| hermes-tern | standalone | (operator's) | 2 | 2 | toolset 2 (plugin-data in 9) | not loaded (port exists in tree) |
| rea, blender | MCP + skills (`plugin.json`) | yes | 2, 1 | 1, 1 | MCP server + skills | not loaded |
| google | model-provider | yes | 3 | 3 | nothing (default install) | not loaded |
| 3 non-catalog standalone | hooks | no | 3/1/... | | hooks 3 | not loaded |
| 2 community model-provider | model-provider | no | 1, 1 | | fallback 1 each (one is `main`'s former Copilot, left core 1da2eb42dc) | not loaded |
| 1 community memory provider | memory | no | 1 | 1 | memory.provider 1 | not loaded |

Turns: the configured provider is reachable on 7 of 14 by resolution (the 7 others name directsdk); the
lead's 5 of 14 is the one-shot judge's count, re-measured below. Order of the round: (1) directsdk (blocks
7 profiles' turns), (2) fallbacks (directsdk 2, Copilot 1, Morph 1) and the features in use (mobile
connector 14, spotify 3, tern 2 via its existing port, MCP+skills 2), (3) the rest.

## R2.2 Restatement: provider plugins and their sign-in (before code)

A model provider that is not an HTTP endpoint on one of Hermes' wires: Claude Code driven as a child
process (directsdk), an editor agent over ACP (copilot-acp), or an HTTP wire whose bearer is minted from
another token (Copilot exchanges a GitHub token for a short-lived one). From the user's side it is one more
entry for `model.provider` (and fallbacks, side tasks, `hermes model`), with a sign-in they run once.
Inputs: the conversation as Hermes sends any provider (messages, tools, model, reasoning, limits, the
session id), the profile's settings and environment, a stored credential. Output: the assistant turn,
streamed. State: the credential (in `auth.json`, the host's store: one place for `hermes auth`, `main`
reads it too), the plugin's own data. It must never: hand the plugin another provider's credential or the
whole of Hermes' environment; let a hang or raise in plugin code stop a turn other than with a classified
error; register a provider over a built-in one; import the plugin before a turn uses its provider. Hard:
the transport is arbitrary code, so the contract must be small and wire-shaped (so the host's recovery,
fallback and transcript work unchanged); refresh must be single-flight across processes, which only the
host can do; and the old plugins reach for ~35 internals each (secret scopes, pools, config readers).

References read: **pi** (`docs/extensions.md` `registerProvider`: `oauth {login(callbacks), refreshToken,
getApiKey}`; `streamSimple` for a custom transport). Took: the plugin owns sign-in and refresh *logic*,
the host owns *storage* and when to refresh; a custom transport is one streaming function. **Home
Assistant** (`helpers/config_entry_oauth2_flow.py`: `AbstractOAuth2Implementation.async_refresh_token`,
`async_resolve_external_data`, device authorization, `OAuth2Session.async_ensure_token_valid`). Took: the
token lives in the host's entry, the implementation only turns external data into a token and a token
into a fresh one; the host checks expiry before each use. Rejected: HA's async flow framework (Hermes'
sign-ins are terminal/Desktop prompts). **llm** (`llm/models.py` `Model.execute(prompt, stream, response,
conversation)`, `needs_key`/`key_env_var`). Took: a model plugin yields chunks and the host builds the
response; keys are named data. **The model lead's types** (`hermes.model`: `Provider` rows, `Route`,
`ChatRequest`, `AssistantTurn`, the chat-completions `Accumulator`, `AuthStore.transact`, `Pool`). Took
the chat-completions chunk as the transport's output: the host folds it with the accumulator it already
has, so a transport cannot invent a turn shape the transcript does not know.

Design (API 1.1, additive):
- `[[provider]]` gains `transport = "module:function"` (instead of `wire` + `base_url`): `function(call:
  ProviderCall) -> Iterable[chunk dict]` (OpenAI `chat.completion.chunk` shape). `ProviderCall` carries
  `provider`, `model`, `messages`, `tools`, `max_tokens`, `temperature`, `reasoning` (`enabled`, `effort`),
  `session_id`, `purpose`/`task`, `timeout`, `response_format`, `cache_ttl`, `credential` (the stored
  credential the host chose, or None), `environ` (the profile's environment through the host's child
  allowlist plus the names the manifest declares in `env`), `cancelled()`; plus `plugin`. A failure is
  `ProviderError(message, reason=..., retryable=, fallback=, status=, retry_after=)`; any other exception
  is an `unknown` error with its words.
- Other `[[provider]]` keys: `models`, `default_model`, `aux_model`, `aliases` (model id -> wire id),
  `context_window`, `env` (variables the transport may see), `sign_in = "module:function"`, `refresh =
  "module:function"`.
- Sign-in: `sign_in(ui: SignIn) -> Credential` (`SignIn.show(text)`, `.open(url)`, `.ask(prompt,
  secret=)`) and `refresh(credential) -> Credential`; `Credential(kind, secret, expires_at, label, extra)`.
  The host stores it as a pool row of the provider in `auth.json` (the model lead's `AuthStore`, one
  locked transaction), refreshes single-flight under the store lock when `expires_at` is near, and passes
  the current one in `ProviderCall.credential`. A plugin can name only its own providers' rows.
- Host side: `hermes.model.Provider.transport` (a callable, never parsed from TOML) and
  `Catalog.with_rows(extra)` (a plugin row never replaces a built-in id); `client.complete` hands a route
  whose row has a transport to it. `hermes.plugins._bind_model`: the profile's plugin rows (manifests
  only) and the transport adapter (call boundary, chunks folded by the chat accumulator). The agent opens
  plugins before the route and passes the table to `resolve` and the `Caller` (fallbacks).

## R2.3 Upgrade path (argument before code)

Restatement: a user starts the new Hermes on a home written by `main`. Their plugins are directories with
`plugin.yaml` (or `plugin.json`) that this build cannot load. They must keep working without the user
doing anything for plugins we have ported, be told plainly what to do for the rest, keep their data and
settings, and be able to go back to `main` and find everything where they left it.

`main`'s intent (`git log`): 7adcd5e76d installs `default: true` official/verified catalog entries in every
home once, at their reviewed pin, records it (`_default_plugins_installed`) so a removal sticks, honours
`security.allow_lazy_installs`, and fails open with backoff; e21ccdd7dc and the left-core migration
(`hermes_cli/left_core_migration/__init__.py`, 009e20cfc1) install the catalog plugin of a feature that left
core for every home that used it, without a prompt, because "its users already accepted its dependencies".
The intent: a user who already uses a feature never loses it to a packaging change, and only reviewed,
pinned code arrives unasked.

Decision: **bundled ports are substituted, not installed.** Ported plugins ship inside Hermes (`plugins/<id>/`
in the release, the same tree as the rest of Hermes, so their identity is pinned by the Hermes release the
user chose to run: no network, no new trust). When a profile has an old-contract plugin `<id>` installed and
Hermes carries a port with the same id, the port is what loads for that profile (same id, so the same
`plugins.enabled`/`disabled` lists, the same `plugins.entries.<id>.settings`, the same
`plugin-data/<id>/`). Nothing in the home is written: the old directory stays where `main` left it, so
going back to `main` finds it unchanged (item e), and there is no migration state to get wrong. This is
stronger than the lead's "official plugins arrive without a prompt": no arrival at all, and it applies only
to plugins the user installed themselves. Plugins without a bundled port are never imported, and every
surface that would have used one names it with what to do (item a). Catalog ports by their authors (a
`plugin.toml` in the upstream tree at a new pin) take the normal `hermes plugins update`, which asks.
Data (item c): the port reads the same files; a port that moved a credential (spotify) reads the old place
through the host's auth store. Requirements (item d): a port declares exact pins, installed through `pm`
into the install's environment at first activation; a failure marks that plugin failed with the package
named, Hermes runs on.

## R2.3d Python requirements through `pm` (design; not built)

`pm` has no plugin-requirements API (its plan lists it as not done) and none of the ports needs one yet (directsdk,
spotify, tern, homeassistant are standard library only); the first that will is the mobile connector
(`cryptography`). Design: a plugin's exact pins go into a side environment of its own, `pm.environment_python(layout,
"plugin-<id>", pins)` (the store's Python and uv, the install's lock and upstream; `security.allow_lazy_installs`
honoured), built at `hermes plugins enable`/`install` where a person sees progress, never inside a turn. At
activation the host appends that environment's site-packages to the import path (Hermes' own packages win), then
checks the pins against what imports; a conflict with Hermes' own version, or an environment that is not built,
fails that plugin's activation as `requirements: needs <pin> (run hermes plugins enable <id>)`, and Hermes runs on.
A side environment rather than the app venv: a plugin's pins can never change Hermes' own packages, and removing
the plugin removes its environment. Ask for pm: an API to build/remove a side environment by name without the
project's own packages (today `environment_python` builds the checkout's project into it).

## R2.4 The adapter question: measured, verdict

`scripts/compat/plugin_surface.py` (output `_refs/tmp/plugins/r2/surface.md`). 34 plugins: the 28 official and
6 others installed in the homes (52 installs). They use 50 of `main`'s ~71 context members and import **422
distinct names from 143 of `main`'s modules** (tests and evals left out); 330 of those names are used by one plugin
only, 43 by two. Bounded adapter, loads only plugins whose every import is offered and whose context members an
API 1 kind backs:

| Adapter offers the N most-used internal names | Plugins it loads | Installs |
|---|---|---|
| 0 | 7 of 34 | 7 of 52 |
| 25 | 7 | 7 |
| 100 | 9 | 8 |
| 422 (all) | 18 | 17 |

The 7 it loads with no internals at all are data plugins (MCP + skills in `plugin.json`: rea, blender, snyk,
touchdesigner, accent-picker's page) and two hook-only plugins. The three most installed (mobile connector 14,
directsdk 9, qqbot/weixin 4) import 47, 36 and 42-48 internal names from 14-21 modules, and their behaviour
depends on those modules' semantics (secret scopes and multiplexing, the credential pool's statuses, the gateway's
adapter base class), not just their names. Prototyping the adapter on them would mean re-implementing those
modules of `main` under their old names. **Verdict: too wide to bound; recommend ports, not an adapter.** What is
cheap and bounded instead: (1) read `plugin.json` (agent-plugins.org: MCP servers + skills, pure data) natively as
a manifest, which loads 5 official plugins and 3 installs with no code import (needs the plugin MCP and skills
bindings the tools layer does not consume yet); (2) ports that keep the plugin's own modules and replace only the
reaches into `main` (the directsdk port changed 2 upstream files in ~10 places and added 3 small files).

## R2.5 Trusted inbound for plugin platforms (security; nothing built)

`main` lets a platform registry entry say `trusted_inbound=True` (`gateway/platform_registry.py:126`): its senders
skip allowlists and pairing (`gateway/authz_mixin.py:890`), as the webhook platform's HMAC-verified events do.
`c19dd99597` stopped a user plugin from marking a *core* platform trusted; a plugin's own platform may still mark
itself. Threat: whoever can deliver a message to that platform's endpoint (a Home Assistant event source, a shared
bot, a misconfigured relay) drives the agent with the user's tools (terminal, files, credentials in reach) without
the user ever naming them; and a plugin, being code the user installed for another reason, could set it on a chat
platform. Recommendation: the trust is the user's to grant, not the plugin's to declare. A plugin platform may
*request* it (`[[platform]] trusted_inbound_reason = "..."`, shown at install and in `hermes plugins show`); it takes
effect only when the user sets `platforms.<name>.trusted_inbound: true` in config, and `hermes gateway status` prints
it as a warning line. Until the operator decides, nothing is built: Home Assistant users add
`group_allowed_chats: [ha_events]` (documented in its README), which is the same grant made explicit.

## R2 decisions for the operator

1. **Ports, not an adapter** (R2.4): the old surface is 422 internal names from 143 modules; a bounded adapter loads
   7 of 34 plugins.
2. **Shipped ports stand in, nothing is installed** (R2.3): a port in the release loads for a home's old plugin of
   the same id; the home is untouched, so `main` still finds its plugin. Applies to directsdk, spotify, hermes-tern,
   homeassistant today.
3. **Plugin API 1.1** (additive): provider transports, sign-in/refresh through the host's auth store, a plugin's own
   auth state (`[plugin] auth`). `Classified.fallback` and `Reason.plugin_unavailable` added to the model layer.
4. **A plugin provider's program gets the child allowlist** plus declared names, not Hermes' whole environment
   (REASONS row); the CLI's steering variables equal `main`'s.
5. **Spotify's login carries over** (3.1.0 stores it in `auth.json` `providers.spotify` again, through the API).
6. Trusted inbound: the user grants it in config, the plugin only asks (R2.5). Not built.
7. Copilot is a community-catalog plugin in `main` (left core in 1da2eb42dc), not a built-in: it is the plugins
   lead's to port, not the model lead's. Not ported this round (see not done).

## R2 not done

- Copilot (1 profile's fallback) and Morph (1 profile's fallback): community-catalog provider plugins. Their code is
  not in the public official catalog checkout, and the homes' copies may not be copied into the tree; a port means
  writing Copilot's device-code sign-in and token exchange fresh (the API now has `sign_in`/`refresh`; a Copilot
  plugin would be a `wire = "chat"` provider whose credential is the exchanged token) and Morph is one data row
  (`wire = "chat"`, its base URL and `MORPH_API_KEY`). Today a fallback to either fails with the unloaded-plugin
  note; the primary provider of both profiles works.
- Python requirements through pm (R2.3d: design written; no ported plugin needs one yet).
- The mobile connector port (14 installs; no profile has a paired phone, so nothing visible is lost today), qqbot,
  weixin (installed by `main`'s default installer, not configured), advanced-delegation, google (unused).
- Plugin MCP servers and skills reaching the tools layer (needed by `plugin.json` data plugins and by ports with
  skills); `hermes model` listing plugin providers; directsdk's `/usage`, live model picker and cost estimate.
- Sending to a chat later and reading transcripts (the two largest gaps from round 1), the page assets route, the
  hermes-tern frontend.
- Found for the tools lead: `tools/specs/_host.native_tool_images` is always False, so every vision-capable model
  is offered the text-first browser and no native screenshots where `main` offers them (not plugin-specific).

## Start-up (round 2, `_refs/tmp/plugins/bench/results-r2.json`, 5 alternating runs, load 10-13)

`hermes --version` median (min-max): 0 / 1 / 20 plugins 28 (26-1344) / 31 (27-1388) / 28 (26-1361) ms; `main` 198 /
186 / 186. Unchanged from round 1 (26/26/25 at load 4): `--version` reads no plugin folder. `-z` one turn: 676 / 516
/ 552 ms vs `main` 1259 / 1157 / 1133. The maxima are each side's first cold run.

## R2 progress log (newest first)

- 9cfc2088a0 (head, merge point): 4ed85cf3fb sign-in/refresh through the host's auth store (`hermes.plugins.signin`,
  `hermes auth add <plugin provider>`, refresh single-flight under the store lock; broken variant
  `evidence/broken_refresh_single_flight.txt`); 398a3e1c34 provider containment test (two broken variants:
  `evidence/broken_provider_containment.txt`); a7b448948b `[plugin] auth` + `plugin.auth_state`, spotify 3.1.0 login
  back in `providers.spotify` (item 3c); 3f9b3e7943 REASONS rows; c9e81b908f reference + directsdk PORTING;
  9cfc2088a0 status names a plugin provider by its label. Judges at the head: plugin suites green (property,
  integration, e2e), turn battery 14/14 (at 4b01b6a224), read subset (status, doctor, plugins list, tools list, config
  check, auth list) 90/90 on all homes, contracts `--only cli,outputs,turns` MATCH 492 of 492. Lines: host
  `src/hermes/plugins` 3,579 (+530), SDK 2,112 (+190), new port files 306 (+ upstream's 4,460 kept), other leads'
  packages +220/-25. `--version` 28/31/28 ms with 0/1/20 plugins.

### Interfaces added for other leads in round 2 (please keep)

- model: `Provider.transport` (a `Transport`, never from TOML), `Provider.context_window`, `Catalog.with_rows`,
  `catalog`/`Catalog`/`Transport` exported; `client.complete` hands a transport row to its transport;
  `resolve` ignores a stored base_url for a transport row and passes `table` to `credential_for`;
  `Caller(table=)` for fallbacks; `Classified.fallback` (False: `_fall_back`/`_eager_fallback` skip);
  `Reason.plugin_unavailable` (ladder FALLBACK, ABORT).
- agent: `_open.Setup.providers` (the table with plugin providers), plugins opened before the route; a `RouteError`
  from `setup` names the unloaded plugin its provider comes from (`_explained`); `_compacting` passes the row's
  `context_window`; `failures.toml` `[rejected] plugin_unavailable`.
- tools: `SurfaceContext.plugin_providers` (vision_analyze counts a plugin provider as able to serve the side task).
- cli: `_auth_add` runs a plugin provider's sign-in; `_auth_pool.is_known_pool` takes plugin pools; REPL prints
  `previous_api_notice` under the banner; `status` resolves with plugin providers.
- rpc: a new session gets a `notice` (warning) naming the profile's unloaded previous-API plugins.
- compat: `homes.py --keep-plugin-provider` (turn battery keeps a plugin provider that has a stand-in, `PLUGIN_CLIS`).

- 4b01b6a224 merge point. After (table script at 769a2ae1f8): directsdk loads (shipped port) on 9 of 9 installs,
  spotify 3 of 3, hermes-tern 2 of 2; turns reach the configured provider on 14 of 14 (before 7). Still lost:
  2 community-catalog provider fallbacks (Copilot, Morph: not ported, see "not done"), 1 community memory
  provider, hooks of 3 non-catalog plugins, mobile connector (14 installs, but no profile has a paired phone:
  only `preview_key` in its data, so nothing a user sees today), MCP+skills (rea, blender: plugin.json, pure data;
  the plugin MCP and skills bindings are not consumed by the tools layer yet).
  Item 4 measured (`scripts/compat/plugin_surface.py`, `_refs/tmp/plugins/r2/surface.md`): 34 plugins (28 official
  + 6 others installed), 50 of main's ~71 ctx members used, **422 distinct internal names from 143 of main's
  modules**; 330 names used by exactly one plugin. An adapter offering 0 internal names loads 7 of 34 (7 of 52
  installs: the data-only and hook-only ones); offering the 100 most-used loads 9 (8 installs); offering all 422
  loads 18 of 34 (17 of 52), the rest need context members no API 1 kind backs. Verdict: too wide to bound.

- 64dfe471a6 API 1.1 provider transport (SDK `hermes_plugin.provider`, `hermes.model.Provider.transport`,
  `Catalog.with_rows`, `Classified.fallback`, `Reason.plugin_unavailable`, `_bind_model`, agent passes the
  table), shipped-port substitution (`_discover.port_of`, `Origin.PORT`), provider-only plugins on while
  installed, and the directsdk port (`plugins/claude-subscription-directsdk-experimental`, upstream b108680
  with `_hermes.py` + `provider.py` replacing every reach into `main`). 76b3875ee0 transport rows ignore a
  stored `process://` base_url. Judge (`_refs/tmp/plugins/r2/judge/pair.sh`, `tests/e2e/fake_claude.py`):
  `main` + original plugin vs this build + port, same home path, `agent.image_input_mode: text`: SAME for
  hello, a read_file round trip (replay carrier), reasoning_effort high. Real profile profile-4b1f9e copy: one-shot
  passes through the port with its `claude_config_dir` setting applied. Found (tools lead):
  `tools/specs/_host.native_tool_images` is always False, so for every vision model `main` offers native
  screenshots and this build does not (not plugin-specific; the judge sets text mode to isolate it).
  Harness: `homes.py --keep-plugin-provider` (turn battery keeps a plugin provider that has a stand-in).
  Running: turn battery before (base a0db6b849f) and after, all homes.

- f2e24eda37 table script; plan sections R2.1-R2.3 written. Next: API 1.1 provider transport (SDK, model
  rows, host binding), then the directsdk port with its judge (fake `claude` recording argv, files, stdin;
  `main` + original plugin vs the rewrite + port on a synthetic home), then bundled-port substitution.

# Round 1 (kept as the record; the design below is still in force)

## Restatement (in my words, before any design)

A plugin is someone else's code that adds things to Hermes: a tool the model can call, a model provider, a
chat platform, a web-search or image provider, a memory provider, a slash command, a `hermes <name>` command,
a dashboard or desktop page, a section of the system prompt, or code that runs at a moment of a session (a
hook). A user finds plugins in a catalog, installs one into a profile, turns it on or off, updates it and
removes it. Inputs: a plugin's directory (its manifest and code), the catalog, the profile's config (which
plugins are on, each plugin's settings). Outputs: the plugin's contributions inside each Hermes process that
needs them, and the `hermes plugins` commands' answers. State: installed plugin directories with an install
record per profile, the on/off lists in `config.yaml`, each plugin's data folder.

It must never: import a plugin on a path that does not use it (`hermes --version` stays at 30 ms); let a
plugin that fails to import, raises or hangs take a surface down; let a plugin replace a built-in silently;
leave a profile half-installed after a crash or a failed install; change a running conversation's tool list
or system prompt (that would break the user's prompt cache); install code the user was not shown.

What is hard: plugins are arbitrary Python running in Hermes' process with the user's credentials within
reach, so "capabilities" can only be consent and audit, not a sandbox; Hermes must know what a plugin offers
(tool schemas, command names, platform names) without importing it, yet authors want to write ordinary
code; the API must keep a plugin written today loading while Hermes' internals keep changing; one gateway
process serves many profiles, each with its own plugins, versions and settings.

## Reference reading (what I took and rejected)

- **Home Assistant** (`homeassistant/loader.py:297` `Manifest`, `:456` `ComponentProtocol`, `:778`
  `Integration.resolve_from_root`; `config_entries.py:163` `ConfigEntryState`, `:1382` `async_on_unload`;
  `setup.py:98` slow-setup warning and cap; `requirements.py`; `components/demo/manifest.json`).
  Took: the manifest is read and validated without importing the integration; requirements are installed
  before import; a lifecycle as an enum with a `recoverable` flag (`SETUP_ERROR`, `SETUP_RETRY`,
  `FAILED_UNLOAD`); teardown registered as callbacks (`on_unload`) so setup and unload cannot drift; a
  blocked-versions table (`BLOCKED_CUSTOM_INTEGRATIONS` with `lowest_good_version`) as the kill list; custom
  integrations imported under a namespace the host owns (`custom_components.<domain>`). Rejected: platforms
  discovered by file name (`sensor.py`) — implicit, and Hermes' contribution kinds are not files.
- **pi** (`packages/coding-agent/docs/extensions.md`, `packages.md`, `security.md`). Took: the plain trust
  statement ("runs inside the process with the same permissions ... load only from sources you trust"),
  project-local extensions only after the project is trusted, "a factory may run in invocations that never
  start a session: start background resources at session start, close them at shutdown", the handler
  composition table (notification / mutation / chained transform / gate / last override), and a package
  that bundles extensions, skills and prompts as one unit; a failed package install warns and skips, never
  stops the program. Rejected: registration only by running code (Hermes then cannot list or describe a
  plugin, or build `tools[]`, without importing every plugin).
- **oh-my-pi** (`extensibility/plugins/types.ts`): settings declared in the manifest with `type`,
  `default`, `secret` (masked in UI and logs) and `env` fallback. Took as is.
- **opencode** (`packages/plugin/README.md`, `src/promise/plugin.ts`, `src/promise/rpc.ts`,
  `src/gui/plugin.ts`). Took: the SDK is a separate package the host resolves to its own instance; the
  plugin context is split into named domains (`ctx.tool`, `ctx.storage`, `ctx.rpc`, ...); a plugin's RPC
  methods and events are a declared, namespaced definition; one package carries server, TUI and GUI halves
  under separate entry points; setup may return a cleanup. Rejected: imperative `transform` editors over
  every registry (too much surface; Hermes' registries are data).
- **llm** (`llm/plugins.py`, `llm/hookspecs.py`) and **datasette** (`datasette/plugins.py`,
  `hookspecs.py`). Took: discovery of installed distributions through the `entry_points` group; the core's
  own features registered through the same contribution points (datasette's `DEFAULT_PLUGINS`); static
  assets found beside the plugin's package (`static/`). Rejected: pluggy hook calls with every plugin
  imported at start-up (`load_setuptools_entrypoints` imports all of them on every command).
- **inspect_ai** (`_util/entrypoints.py:7` `ensure_entry_points(package)`, `model/_registry.py`). Took:
  load a plugin only when a name it owns is asked for, names namespaced by package, load errors recorded and
  reported instead of raised.
- **pydantic-ai** (toolsets: `FunctionToolset`, wrapper toolsets for approval): a tool is a value with a
  schema and an executor, and wrapping (approval, prefixing) is done by the host, not the tool.

## Design

### The smallest complete plugin

```
hello/
├── plugin.toml
└── hello.py
```

`plugin.toml`:

```toml
[plugin]
id = "hello"
name = "Hello"
version = "0.1.0"
api = 1
description = "Greets people by name."

[[tool]]
name = "greet"
description = "Greet someone by name."
handler = "hello:greet"

[tool.parameters]
type = "object"
required = ["name"]
properties.name = { type = "string", description = "Who to greet" }
```

`hello.py`:

```python
from hermes_plugin import ToolCall


def greet(args: dict, call: ToolCall) -> str:
    return f"Hello, {args['name']}!"
```

Try it: `hermes plugins install ./hello`, `hermes plugins enable hello`, then any new chat offers `greet` to
the model. `hermes plugins validate ./hello` checks the manifest without running the code; `hermes plugins
doctor hello` imports it and checks every handler it names.

### The idea in one paragraph

Everything Hermes must know before running a plugin's code is data in `plugin.toml`: who the plugin is, the
API version it targets, what it contributes (tool schemas, command names, platform names, prompt text) and
what it needs (settings, secrets, Python packages). Code is named by `module:function` and imported the
first time it is needed, inside a namespace Hermes owns. A plugin imports only `hermes_plugin` (the SDK,
standard library only, published as `hermes-plugin-sdk`); each handler is handed a typed context carrying
the plugin's own handle (`Plugin`: settings, secrets, data folder, log, side-task model, session facts,
events to its frontend). The host turns each declaration into a row of the registry that already exists
(`ToolSpec`, `PlatformSpec`, a slash-command row, a prompt section, ...), so built-in and plugin
contributions take the same path. Plugins run in Hermes' process: capabilities are what the manifest
declares and the user is shown, not a sandbox.

### Contribution points (what `main`'s `ctx.register_*` calls become)

| Kind | `plugin.toml` | Code signature | Where it shows up | Host binding |
|---|---|---|---|---|
| Tool | `[[tool]]` name, description, parameters (JSON Schema), handler, toolset (default: the plugin id), emoji, available, parallel_safe | `handler(args, call: ToolCall) -> str \| dict \| list`; raise `ToolError(msg)` | `tools[]` of new sessions where its toolset is on | `ToolSpec` rows passed into the surface build |
| Hook | `[[hook]]` event, handler | `handler(event, plugin) -> answer` (event classes and rules in `hermes_plugin.hooks`) | at the moment named | one dispatcher per profile |
| Prompt section | `[[prompt]]` id, text \| handler | `handler(facts: PromptFacts, plugin) -> str` | system prompt of new sessions, fixed for the session | prompt extras |
| Slash command | `[[command]]` name, description, args, aliases, handler | `handler(call: CommandCall) -> str` | `/name` in every chat surface | rows beside the slash registry |
| CLI command | `[[cli]]` name, help, description, arguments, handler | `arguments(parser)`; `handler(args, ctx: CliContext) -> int` | `hermes <name>` | routed by the entry before argparse fails |
| Platform | `[[platform]]` name, label, env, factory | `factory(setup: PlatformSetup) -> Adapter` (the gateway's adapter contract, in `hermes_plugin.platform`) | the gateway serves it when configured | `PlatformSpec` rows |
| Model provider | `[[provider]]` id, label, wire, base_url, key_env, models | data only | `hermes model`, `model.provider` | rows beside `providers.toml` (model lead) |
| Backend | `[[backend]]` family (`web_search`, `image`, `speech`, `memory`), name, label, factory | `factory(plugin) -> object` of the family's protocol | chosen by the family's config key | each family's owner |
| RPC method | `[[rpc]]` method, handler; `events = [...]` | `handler(params, call: RpcCall) -> JSON`; `plugin.emit(session, event, payload)` | clients call `plugin.call`; events arrive as `plugin.event` | two rows in the rpc method table |
| Session env | `[[env]]` names, handler | `handler(session_id, plugin) -> {name: value \| None}` | every command the agent runs | the exec layer's child environment |
| Side task | `[[task]]` name, label, description | `plugin.complete(task, system, user, json=...)` | `auxiliary.<name>` config, model picker | auxiliary route resolution |
| Page | `[[page]]` surface (`dashboard`, `desktop`), entry, label, icon | an ES module the app loads | a page in the app | assets served contained; mounting is the app's |
| Skills | `[plugin] skills = "skills/"` | `SKILL.md` folders | the skills index | skill roots |
| Lifecycle | `[plugin] setup = "mod:setup"` | `setup(plugin) -> None`; `plugin.on_close(fn)` | once per profile per process, before first use | the activation |

### Answers to the design questions

1. **Unit and discovery.** Weighed: a Python distribution with an entry point (llm, datasette: one venv for
   all profiles, every plugin imported to learn what it offers, needs pip in Hermes' environment); a
   directory with a manifest (Home Assistant's custom components, pi's extension folders, `main`'s
   `plugin.yaml`); both. Chosen: **a directory with `plugin.toml`**, installed per profile under
   `<profile>/plugins/<id>/` (the path users have today), plus `<cwd>/.hermes/plugins/` only with
   `HERMES_ENABLE_PROJECT_PLUGINS` truthy (`main`'s fix `10d719ac1b`). The directory name must equal the
   manifest `id` (closes `main`'s impostor case). Entry-point distributions are a later addition (they would
   be discovered the same way, by reading their packaged `plugin.toml`), not in round 1.
2. **Manifest.** `plugin.toml`, parsed by the SDK with `tomllib` (standard library; the SDK must not need
   YAML, and reading twenty manifests costs about a millisecond). Identity (`id`, `name`, `version`,
   `description`, `author`, `license`, `homepage`, `tags`), `api`, what it provides (the tables above),
   what it needs (`python` exact pins, `secrets`, `[settings.<key>]` with `type`, `default`, `label`,
   `description`, `choices`, `env`, oh-my-pi's shape). Strict: an unknown key is a problem, so a typo fails
   `validate` instead of doing nothing. A directory with only `plugin.yaml` is a plugin for `main`'s API: it
   is listed with that reason and never imported. Hermes lists, validates and describes a plugin from the
   manifest alone.
3. **Contribution points.** The table above: 14 kinds replace `main`'s ~75 `ctx` members. Each is a
   declaration plus a `module:function`, never an imperative registration, so Hermes knows the whole
   contribution without importing (VS Code's `contributes`, Home Assistant's manifest). Dropped on purpose:
   overriding built-in tools (`main` gated it three times and it was bypassed twice); the plugin event bus
   (no consumer among the 29); idle tasks, middleware, approval transports, login backends, terminal
   environments, context engines, delegation providers (one consumer or none each; a later minor version
   can add any of them as a new kind).
4. **Lifecycle.** On disk, per profile: absent, installed (disabled), enabled; install, enable, disable,
   update and remove move between them, each one transaction (staging folder `.install-<id>-*`, validate,
   rename into place, then the install record, then the config list; a crash leaves either the old state
   or the new one, and `repair()` finishes or rolls back a half-done one). In a process, per profile:
   `not loaded -> loading -> active | failed(stage, reason)`, `active -> closed`; activation is lazy (the
   first tool call, hook, command or platform start that needs the plugin). A running session keeps the
   tool list and prompt it started with (the prompt cache); a disabled plugin's tool in a pinned list
   answers "plugin X is disabled" instead of running. An update replaces the directory; a process picks up
   the new code when it next activates the plugin (new processes; the gateway re-activates for new
   sessions), because Python cannot unload a module safely.
5. **Trust and isolation.** Weighed: in-process with declared capabilities (`main`, pi, opencode, Home
   Assistant); a subprocess speaking a protocol (`main`'s `plugins.isolation: host`, which left 13 ctx
   members unsupported); MCP as the boundary for tools. Chosen: **in-process, said plainly**, with every
   SDK value and host method JSON-shaped so a subprocess host can come later without an API change
   (survey lesson 5.9). What is enforced: nothing runs on discovery or listing; a plugin loads only when
   enabled; project plugins only on opt-in; names are checked against built-ins and other plugins at the
   sink (a clash is refused, never an override); install shows the source, commit, contributions, secrets
   and packages and asks; the install record (never a file in the plugin tree) is the provenance; every
   path from a plugin (assets, skills, refs) is resolved and contained; git clones are https or a local
   path, no credentials, no hooks, no submodules. Tools that need isolation can ship an MCP server.
6. **Versioning of the API.** `api = 1` or `api = "1.2"`. Within a major version the API only grows; a host
   offering 1.N loads 1.M for M <= N and refuses a newer minor with "needs plugin API 1.M; this Hermes
   offers 1.N: update Hermes". A new major keeps the previous one loading for at least two releases. The SDK
   version is the API version (`hermes-plugin-sdk 1.N.x`). This replaces the feature probing 13 of the 29
   plugins do (`hasattr(ctx, ...)`, `dataclasses.fields(PlatformEntry)`).
7. **Failure containment.** Import and `setup` run on a worker thread under `plugins.load_timeout_seconds`
   (10 s, `main`'s key); an import error, a raise, `SystemExit` or a timeout marks the plugin
   `failed(stage, reason)` for this process and nothing it declared is offered. A tool that raises answers
   an error result; a hook runs under `plugins.hook_callback_timeout` (30 s); only `tool.before` fails
   closed. `hermes plugins doctor` imports the plugin in a child process and reports each failure with
   its stage, so a hanging plugin cannot hang the doctor either.
8. **Cost.** No plugin is read on `--version` or any built-in command. A session, the gateway or a plugin
   command reads the manifests of enabled plugins (TOML, no import) and imports a plugin's module only
   when one of its handlers is called. Budget: zero plugins adds nothing; twenty enabled plugins add under
   10 ms to a session's start (measured in slice P8).
9. **Frontends.** `[[page]]` declares an ES module; the host serves files under the plugin's directory at
   `/plugins/<id>/<path>` (realpath containment, a suffix allowlist, only for enabled plugins: `main`'s
   GHSA-mcfc and `8bf99227f0`); the app hands the module its plugin API (the desktop-ui lead's surface).
   A frontend that is its own program (hermes-tern's Tern client) is started by the plugin's `[[cli]]`
   command and talks to Hermes over the public RPC wire, calling its plugin methods through `plugin.call`.
   Dashboard Python routes (`plugin_api.py` in 7 plugins) become `[[rpc]]` methods.
10. **Catalog and `hermes plugins`.** Kept and rebuilt: `install` (catalog name, git URL, `owner/repo`, local
    path), `update`, `remove`, `enable`, `disable`, `list`, `show`/`info`, `search`, `browse`, `validate`,
    `doctor`, `config`, `check-updates`. Not meaningful under the new contract: `capabilities` (contributions
    are the capabilities: prints what each plugin declares), `idle-tasks` (no such kind: prints `main`'s
    empty answer), `trust-update-url` and `auto-update` (no self-hosted update feed in API 1), `adopt` (a
    self-cloned directory with a valid manifest is listed as installed by hand), `pack` (not in round 1).
    The catalog format is kept; an entry whose tree has no `plugin.toml` installs nothing and says it is
    written for the previous API.

### Registries a plugin extends (open today? what opening takes)

| Registry (owner) | Today | Opening it |
|---|---|---|
| tools: `ToolSpec` table, toolsets (tools) | closed: `registry.load()` reads built-in families | `SurfaceContext.plugin_specs: tuple[ToolSpec, ...]` joined by `select`/`build`; plugin toolsets on unless disabled (`main`'s `known_plugin_toolsets` rule). Added on this branch; tools lead to carry into `rw/tools` |
| gateway platforms (gateway) | closed: `platforms.SPECS` tuple | `_assemble._build` iterates `SPECS` plus the profile's plugin specs; the contract types move into `hermes_plugin.platform` and `hermes.gateway.types`/`adapter` re-export them |
| slash commands (cli, `hermes.slash`) | closed: `commands.json` | a `Registry.with_extra(rows)` and a handler table entry per plugin command |
| CLI table (cli) | closed: static table | entry asks `hermes.plugins.cli_route(home, argv)` before reporting an unknown command |
| rpc method table (rpc) | closed: `METHODS` | two rows: `plugin.call {plugin, method, params, session?}` and the session event `plugin.event {plugin, event, payload}` |
| prompt (agent) | closed: `prompt.build(inputs, extras)` | `Extras.plugin_sections: tuple[str, ...]` placed after memory |
| hooks (agent, tools) | none | `SessionOptions.hooks` and `ToolContext.hooks` calling `Hooks.fire(event)` at the moments listed |
| model providers (model) | closed: `providers.toml` | `providers(extra=...)` / `resolve` reading extra rows |
| memory (agent) | `SessionOptions.memory` takes an instance | the host builds it from `[[backend]] family = "memory"` |
| auxiliary tasks (model, agent) | `auxiliary_request(config, task, main)` | works for any task name already; the picker lists declared tasks |

MCP-only packages (blender, snyk, touchdesigner, rea, meshy: 5 of the 28) become `[[mcp]]` name, command +
args or url, env: the server joins the profile's MCP servers while the plugin is enabled (tools lead's `Hub`
takes extra server rows).

### Paper check against three plugins (done before code)

- **hermes-tern.** 4 tools -> `[[tool]]` (schemas move from Python dicts to TOML; handlers take
  `(args, call)` and read `call.session_id` instead of a `session_id=` kwarg); `hermes tern` -> `[[cli]]`
  with `arguments = "launch.launcher:arguments"`; the `tern_charts` side task -> `[[task]]` +
  `plugin.complete(..., json=True)` (replaces `ctx.llm.complete_structured` and the class-name match on
  `AuxiliaryClientUnavailable` with `NoModel`); 2 prompt sections -> `[[prompt]]` (static text for PR
  linking; a handler for the Tern rendering section, which needs `PromptFacts.client` and the session
  id); session env -> `[[env]]`; 6 RPC methods -> `[[rpc]]`, 3 events -> `events` + `plugin.emit`;
  `enterprise_hosts` -> `[settings.enterprise_hosts]` (same config path `plugins.entries.hermes-tern.settings`,
  so users keep their value); session DB reads -> `plugin.sessions.lineage/delegator/resolve/latest/get`;
  `plugin_data_dir` -> `plugin.data_dir` (same folder, so links survive); `pm.ensure("node")`,
  `pm.uv_launcher` -> `plugin.program("node"|"uv")`; `hermes_command()` -> `CliContext.hermes`;
  `agent.redact` -> `plugin.redact`; `agent.runtime_cwd` -> `call.cwd`. Not offered: the `-w` worktree helpers
  and the "resume with" exit summary (the plugin keeps a plain resume line). Found gap, fixed in the
  design: `PromptFacts` must carry `client` and `source`.
- **homeassistant.** Platform -> `[[platform]]` with `env = ["HASS_TOKEN"]`; the adapter implements the
  gateway contract (`connect`, `listen(sink)`, `send`, ...) from `hermes_plugin.platform` instead of
  subclassing `BasePlatformAdapter`; HA's settings (`HASS_URL`, allow/deny lists) are `[settings.*]` with
  `env` fallbacks; `HASS_TOKEN` is a secret. 4 tools -> `[[tool]]`. Not offered: injecting a state-change
  event into another platform's session (`gateway.wake.admit_internal_event`) and cron delivery to
  `notify.<target>` (cron lead's delivery table is closed): listed below.
- **spotify.** 7 tools, `hermes spotify login|status|logout` -> `[[cli]]`, `/spotify` -> `[[command]]`.
  The loopback PKCE login is the plugin's own code; tokens move from Hermes' `auth.json` (which plugins
  must not write: `main`'s `4070f011a2`) to `plugin.data_dir/tokens.json` (0600). The client id is a
  setting with `env = "HERMES_SPOTIFY_CLIENT_ID"`.

### What the 28 official plugins and hermes-tern need, and whether API 1 offers it

Full detail: `_refs/tmp/plugins/survey-official.md`. The brief says 31; the repository has 28
(`ls -d */ | grep -v assets`).

| Plugin | Needs | API 1 |
|---|---|---|
| accent-picker | desktop status-bar item, storage | yes (`[[page]]`; storage is the app's plugin API) |
| advanced-delegation | 2 delegation providers, `/delegation`, CLI, skill, dashboard routes, writes `delegation.*` config | partly: command, CLI, skill, routes as `[[rpc]]`; no delegation providers, no writes to Hermes' config |
| agent-importers | 2 CLI commands, skill; writes memories, skills, SOUL, config, cron; creates profiles | partly: CLI, skill; writing other subsystems is outside the API |
| blender, rea, snyk, touchdesigner | MCP server + skills | yes (`[[mcp]]`, skills) |
| meshy | MCP server, skill, settings, dashboard routes, desktop page | yes |
| bubblewrap, singularity | terminal environment provider (+ prompt section, settings) | no (terminal environments not a kind in API 1) |
| camofox | 11 tools, CLI, 2 hooks, side task, browser page backend, model call, redaction | partly: all but the browser page backend |
| claude-subscription-directsdk, google | model providers with their own transport and OAuth | partly: `[[provider]]` covers endpoints on Hermes' wires, not custom transports or OAuth |
| elevenlabs-music, -sound-effects | tools, skill, dashboard routes, desktop page; late delivery of a result | partly: all but "deliver to the chat later" |
| feishu, qqbot, weixin, xchat | platform, tools, CLI setup; nested agent, approval cards, config mutation, `.env` writes | partly: platform, tools, CLI; not the rest |
| google-meet | 5 tools, CLI, 1 hook, a detached bot process, provisioned node | yes (`program("node")`; the bot is the plugin's own process, stopped `on_close`); Chromium provisioning no |
| hermes-mobile-app-connector | platform, 16 tools, 13 hook names, dashboard routes; writes sessions, creates cron jobs | partly: platform, tools, routes, 8 of its 13 events; no session writes or cron |
| hermes-security | 9 tools, command, CLI, hooks, 7 skills, routes, desktop page, inject a message | partly: all but injecting a message |
| homeassistant | platform, 4 tools; inject into another platform's session, cron delivery | partly: platform, tools |
| langfuse | 11 hooks with full request/response payloads; pricing | yes for hooks (`model.request/response`, `turn.*`, `tool.*`, `session.end`, `subagent.*`); cost estimation no (usage is given) |
| mcp-serve | CLI; call Hermes' tools with policy; send to platforms | partly: CLI only |
| memory-wiki | dashboard + desktop page; read sessions, transcripts, memory files | partly: pages, session facts; transcripts no |
| spotify | 7 tools, CLI, command, loopback OAuth | yes (OAuth is the plugin's own) |
| teams-pipeline | CLI, a handler on another platform's webhook, side-task model, speech-to-text | partly: CLI, side task |
| hermes-tern | 4 tools, CLI, side task, 2 prompt sections, session env, 6 RPC, 3 events, session lineage reads, provisioned node/uv | yes (worktree helpers no) |

Gaps worth a minor version, by how many plugins need them: send to a chat or session later (5:
elevenlabs x2, homeassistant, mobile, security), transcripts read access (3), terminal environments (2),
model-provider transports with OAuth (2), cron jobs (2).

## Host interface table (`hermes.plugins`, for other leads)

Import from `hermes.plugins` (names load lazily: `has_any` first costs one listdir and imports nothing else).

| Name | One line |
|---|---|
| `has_any(home) -> bool` | Whether the profile could hold a plugin (one listdir); ask it before anything else. |
| `Plugins.open(home, environ=None, *, cwd=None, emit=None, complete=None) -> Plugins` | One profile's plugins in this process, read from manifests, records and config (no import). |
| `_shared.shared(home, environ, cwd)` | The process's one `Plugins` per profile (replaced when the plugins folder or config changes); closed at exit. |
| `Plugins.entries`, `Plugins.enabled`, `Plugins.entry(id)`; `Entry(id, path, origin, manifest, state, problems, record)`; `State` (`ENABLED`, `NOT_ENABLED`, `DISABLED`, `INVALID`, `PREVIOUS_API`, `NEWER_API`) | What is installed and why it is (not) usable. |
| `Plugins.call(id, ref, *args, deadline=None) -> value \| Failed` | Call plugin code through the one boundary (activation, every exception, deadline). |
| `Plugins.any_hooks`, `Plugins.hooks() -> Hooks`; `Hooks.fire(event_name, event)`, `Hooks.wants(name)`; `_bind_hooks.ToolHookBridge` | The hook dispatcher and its tool-layer adapter. |
| `Plugins.emit` (settable `Emit`), `Plugins.close()` | Where plugin events go in this process (the RPC server sets it); run every `on_close`. |
| `tool_specs(plugins, builtin=frozenset()) -> (specs, clashes)`; `plugin_toolsets(plugins)` | Plugin tools as `ToolSpec` rows; their toolsets as `toolsets.PluginToolset` rows. |
| `prompt_sections(plugins, facts) -> ((name, text), ...)` | Sections for a new session's prompt. |
| `_bind_gateway.platform_specs(plugins, builtin) -> (specs, clashes)` | Gateway `PlatformSpec` rows (`PluginPlatformSpec`). |
| `_bind_slash.commands(plugins, builtin)`, `_bind_slash.run(plugins, name, args, *, session_id, platform, builtin)` | Plugin `/commands` and their dispatch. |
| `_bind_rpc.call_rpc(plugins, id, method, params, *, session_id, client)` | `plugin.call`. |
| `_bind_cli.route(home, environ, word, args) -> int \| None`, `_bind_cli.hermes_argv(home)` | `hermes <plugin command>`. |
| `_bind_env.session_env(plugins, session_id)`, `_bind_env.mcp_servers(plugins)` | For the tool layer. |
| `install(home, source, ...)`, `update`, `remove`, `enable`, `disable`, `repair(home)`; `Source`, `PluginOpError` | The transactions behind `hermes plugins`. |
| `hermes.plugins.commands` | The `hermes plugins ...` handlers. |

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| P1 | survey, restatement, references, design (this file) | the operator reads it | - | done (plan) |
| P2 | SDK: manifest, API version, contexts, hooks, platform contract, testing helpers | manifest property tests (3 properties, 2 broken variants fail them: `_refs/tmp/plugins/evidence/broken_manifest.txt`) | 1,800 | e56802603b, 3d8fefa57f, 6a741f6907: 1,922 lines (430 of them the gateway contract moved in) |
| P3 | host: discovery, states, records, lists, activation, call boundary, handle, ops | lifecycle property (4 broken variants fail it: `evidence/broken_lifecycle.txt`; found 2 real bugs), containment test | 2,500 | 6ce8304532, 57d3fca371 |
| P4 | bindings: tools, prompt, hooks, CLI route, rpc, slash, platforms, session env, MCP rows | e2e: plugin tool via `hermes -z`; hooks gate/transform/observe; CLI command; REPL slash command | 1,500 | dee39fcb7f, 3d8fefa57f, a3b04783bf, 684a80f855, 91f5a8632f, c32426573a, 592c789d68; host total 3,049 lines |
| P5 | port hermes-tern | 5 integration tests through the real command | 1,700 | a0c086168a, 34fb94cd45: 1,448 lines |
| P6 | port homeassistant (helper, `rw/plugins-ha`) and spotify (helper, `rw/plugins-spotify`) | 7 + 10 integration tests (HA incl. a real `hermes gateway run` round trip) | 2,500 + 1,500 | merged ee9681f5ba, 7b616ddcb8: 1,211 + 1,744 lines |
| P7 | `hermes plugins` commands and catalog | e2e on fresh homes with `main`'s wording; no differential against `main` (see not done) | 2,000 | dee39fcb7f (in the host count) |
| P8 | guide, reference, porting guide; start-up measured | `sdk/python/{README,REFERENCE,PORTING}.md`; bench below | - | 5fcc1e62de, 9e79c9bb79 |

Merged `rewrite/first-principles` (147 commits: tools, model, cli) at 64ece9120f: plugin toolsets now go through
the tools lead's toolset table, hooks run before the approval gate, the slash wiring moved with `hermes.slash`.
Judges after the merge: `capture.py check --only cli,outputs` MATCH 455 of 456 (the one: `cron list` is not built
on the base either); `--only turns,home,db`: turns 36/36, `home/layout.txt` and 3 db files differ for other
leads' areas (cron, kanban, projects, skills snapshot), not plugins.

## Start-up measurements

`_refs/tmp/plugins/bench/bench_plugins.py`, 7 runs per cell, sides alternating, load 3.7-4.3 (other leads'
tests running). Each plugin: one tool and one static prompt section (rewrite), one tool in `register(ctx)`
(`main`). Median (range), ms:

| Command | Plugins | rewrite | `main` |
|---|---|---|---|
| `hermes --version` | 0 / 1 / 20 | 26 / 26 / 25 | 172 / 170 / 174 |
| `hermes -z hi` (one turn, scripted model) | 0 | 327 (318-349) | 731 (709-5,767) |
| | 1 | 346 (335-363) | 714 (695-5,896) |
| | 20 | 352 (339-387) | 721 (704-6,024) |

The rewrite pays nothing with no plugin folder (one `listdir`), about 19 ms once a profile has any plugin, and
about 0.3 ms per further plugin; no plugin code is imported for a turn that does not call it. What limits the
fixed cost: building the SDK's manifest classes and the host's (about 30 frozen dataclasses at roughly 0.3 ms
each), reading `config.yaml` and the TOML. `main`'s `-z` hands the turn to a background gateway it starts on the
first run (the 5.7-6.0 s maxima), which has its plugins loaded already, so its per-plugin cost does not show in
the medians.

## Decisions for the operator

1. Manifest is `plugin.toml`, not `plugin.yaml`: the SDK parses it with the standard library, and old plugins
   are told apart by the file name.
2. No overriding of built-in tools, platforms or commands in API 1 (`main` gated tool overrides and was
   bypassed twice); a clash is not offered and `doctor` says so.
3. In-process only; every SDK value and handle method is JSON-shaped so a subprocess host can follow without
   an API change. Capabilities are what the manifest declares and the user is shown at install: consent, not
   a sandbox (stated in the author guide and at install).
4. Plugins never write Hermes' config, `.env` or `auth.json`; they own `plugin.data_dir` and their declared
   settings (`plugin.set_setting`). Spotify users sign in once more (tokens move to the plugin's folder).
5. Python requirements are declared (exact pins) and checked at enable; installing missing packages is not
   built (refused with the list; `--no-deps` installs disabled).
6. `main` auto-installs and enables four `default: true` official plugins (google, hermes-mobile-app-connector,
   qqbot, weixin) on first CLI use; the rewrite does not. Users of those platforms lose them until ported.
7. `hermes plugins list` on a fresh home shows no rows (`main`'s 56 bundled rows are core features here).
8. Plugin tools are deferred behind `tool_search` and plugin toolsets follow `main`'s toolset rules (`spotify`
   is default-off in `main`'s table, so it needs `hermes tools enable spotify`, as before).
9. The hermes-tern frontend is not ported: it speaks `main`'s gateway wire, and moving its ~87k lines of
   TypeScript to `@hermes/wire` is a frontend job (its plugin RPC becomes `plugin.call` / `plugin.event`).
10. The brief counts 31 official plugins; the repository has 28.
11. A plugin platform cannot mark its inbound trusted (`main`'s `trusted_inbound`); homeassistant users add
    `group_allowed_chats: [ha_events]` (documented). Adding `[[platform]] trusted = true` is a security call.

## Interfaces I added for others

- tools: `SurfaceContext.plugin_specs`; `registry.select` feeds plugin toolsets into `toolsets.Table` as
  `PluginToolset`s; `ToolHooks` protocol and `ToolContext.hooks`; `dispatch._invoke` runs `tool.before` (before
  the approval gate) and `tool.after` around the handler, for the tool that runs (a deferred one too).
- agent: `_open.Setup.plugins` (opened through `hermes.plugins._shared.shared`, one per profile per process),
  `_plugin_specs`, `_plugin_sections`, `_tool_hooks`; `prompt.build.Extras.plugin_sections` (after memory);
  `Session` fires `session.start`, `turn.end`, `session.end` when a plugin declares hooks.
- gateway: the adapter contract types live in `hermes_plugin.platform` (`hermes.gateway.types`/`adapter`
  re-export them unchanged); `_assemble._build` iterates `platforms.SPECS` plus `_plugin_platforms`;
  `Runtime.plugins` closed in `stop`.
- rpc: method `plugin.call` (`PluginCall`, `PluginResult`), event `plugin.event` (`PluginEvent`), handler module
  `handlers/plugins.py`; `packages/wire/src/contract.ts` regenerated.
- cli: `entry._plugin_command` routes a word that is no built-in command to an enabled plugin's `[[cli]]`;
  `hermes.slash.dispatch._plugin_command` answers plugin `/commands` (built-in names win); the `hermes plugins`
  rows of `cli/table/plugins.py` name handlers in `hermes.plugins.commands`.
- Asks (not done by me): tools lead: apply `hermes.plugins._bind_env.session_env` in the child environment
  (`ToolContext.session_env`), take `mcp_servers()` rows into `mcp.Hub`, and load `plugin_toolsets(...)` in
  `hermes tools` / `/tools`; agent lead: `turn.start` (context on the model's copy of the message),
  `model.request`/`model.response` around each model call, `subagent.*`, `approval.*`; model lead: `[[provider]]`
  rows beside `providers.toml`; cli lead: expose `cli/commands/_skills_table.table` (I import the private
  module for the Rich-style table); gateway lead: `home_env` is only used by `/sethome`, the home channel is
  always read from `<PREFIX>_HOME_CHANNEL` (found by the homeassistant port).

## Not done

- Installing a plugin's Python requirements (declared and checked only).
- Bindings waiting on other leads (asks above): session env in the exec layer, MCP rows into the hub, model
  providers, backends (web search, image, speech, memory), `turn.start`, `model.*`, `subagent.*`, `approval.*`
  hooks, pages mounted by the dashboard/desktop app (asset serving with containment is not written either).
- Entry-point distributions as a second plugin source; project plugins are discovered (opt-in) but not
  installable by `hermes plugins install`.
- A differential test of `hermes plugins` against `main` on prepared homes: `main`'s `enable` starts an
  unattended network install of its default plugins, and its listing is dominated by 56 bundled rows, so the
  wording was matched by reading `main`'s code instead (e2e tests pin it).
- `hermes plugins` interactive picker (bare command lists instead), `config` editing (prints; set with
  `hermes config set`), packs, unattended updates, the live catalog fetch (the in-tree catalog is read).
- The hermes-tern frontend port; the three remaining homeassistant gaps (trusted inbound, no home-channel
  prompt, display tier) and its cross-platform delivery; the 25 other official plugins.

## Progress log (newest first)

- 6f92cb1f7f (head): merged both port helpers and `rewrite/first-principles`; docs (guide, reference, porting
  guide), REASONS rows, measurements, plan final. All plugin tests pass on the merged tree (73 incl. regressions).

- 684a80f855 hooks + prompt sections + shared Plugins per profile per process; 91f5a8632f rpc `plugin.call` /
  `plugin.event` (contract.ts regenerated); c32426573a session env + MCP rows (host side only); a0c086168a
  hermes-tern ported (`plugins/hermes-tern`), `plugin.complete` via side-task routes, tool `parameters` may name
  a JSON file; 34fb94cd45 tern integration test (5 pass); 3e12c19629 tern PORTING.md. Next: slash wiring into
  surfaces, SDK testing helpers, guide/reference/porting docs, start-up measurements, merge helper branches,
  differential vs main for `hermes plugins` on prepared homes.
- 57d3fca371 lifecycle + containment tests (found and fixed: stale module after update; record lost on crash
  between swap and record -> install intent file). dee39fcb7f tools binding (deferred behind tool_search as in
  main) + `hermes plugins` commands; 3d8fefa57f platform contract moved to `hermes_plugin.platform` (gateway
  re-exports), gateway binding, CLI route; a3b04783bf slash rows/dispatch (not yet wired into the slash
  registry). Helpers started: `rw/plugins-ha` (wt2/plugins-ha: homeassistant port) and `rw/plugins-spotify`
  (wt2/plugins-spotify: spotify port), both from a3b04783bf; I merge them. Next for me: prompt sections, hooks,
  rpc plugin.call/plugin.event, session env, slash wiring, SDK testing helpers, then the tern port.
- e3613c08a0 SDK as uv workspace member; e56802603b SDK manifest/api/hooks/contexts + manifest property tests
  (broken variants: `_refs/tmp/plugins/evidence/broken_manifest.txt`); 6ce8304532 host core (discovery,
  records, lists, activation, call boundary, ops). Next: lifecycle + containment tests, then bindings (P4).
  Ports P6 to be delegated to two helpers once P4 lands (HA, spotify).
- 2026-12-11: survey agents started (official plugins; main's host + catalog). Reading references and the
  rewrite's registries. Plan skeleton written.

## From rpc (round 4, 2026-12-11): what the wire can and cannot offer a plugin safely

Read against your design (contribution points, "Registries a plugin extends") and the binding on main
(`hermes/rpc/handlers/plugins.py`, rows `plugin.call` / event `plugin.event`). The two rows are the right shape
and I keep them; what follows are the limits the wire will enforce, and the things it will not offer.

Can offer (as built, with these limits I will add in `hermes.rpc`, no change to your SDK surface):
1. `plugin.call{plugin, method, params, session?}` -> `{result}`. Limits: runs on its own small pool (2 threads per
   server), not the write lane: today it sits on `Lane.WRITE` (8 threads shared with `turn.send`, `sessions.*`,
   `config.set`), so 8 slow plugin handlers stall every write of every client. A call longer than 30 s answers
   `internal` ("plugin method timed out") and the handler's thread is left to finish. Params and
   result at most 1 MiB of JSON each (the wire's frame limit applies anyway).
2. `plugin.event{plugin, event, payload}` on a session's stream: replayed with that stream like any frame, so a
   reconnecting client sees it. Limits: only to a session the server already has a stream for (today `streams.emit`
   creates a stream for any id a plugin names, so a plugin can grow the server's memory with made-up ids: I will
   make `emit` to an unknown session a no-op returning False); payload at most 64 KiB (the replay log is bounded by
   frame count, not bytes); event names the manifest declares (you check this already).
3. Page assets (`[[page]] surface = "dashboard" | "desktop"`): served by the rpc WebSocket server's HTTP side as
   `GET /api/plugins/<id>/assets/<path>` (bearer token, like `/api/files/stream`), resolved inside the plugin's
   folder (no `..`, no symlink out), `Content-Type` from the extension, `X-Content-Type-Options: nosniff`. Not built
   yet; it is one route beside `_media.py` when the dashboard or desktop asks for it. The page talks to Hermes
   only through `@hermes/wire` (`plugin.call` and the public verbs), never through a second server.

Cannot offer (and why):
- New typed rows in `METHODS` or new event kinds: the table generates `@hermes/wire`; a plugin row would be unknown to
  every built client, and a plugin could shadow a core verb. Everything plugin-specific stays under the two generic
  rows, namespaced by plugin id.
- Hooks into the wire's own traffic (seeing other clients' frames, rewriting `turn.send`, answering `turn.respond`
  for the user): a plugin acts on the agent through its hooks, never by impersonating a client. An approval card is
  answered only by a person through a client.
- Server-stream events (`session: null`) from plugins: a plugin event is about a session; global notices go through
  `notice` (owned by the server).
- A plugin-chosen credential, route or port: one server per profile, one token.

- compat (2026-12-11): on copies of three real homes, 9 of 14 profiles have `model.provider` set to a catalog
  model-provider plugin written for `main`'s contract; under this build no turn on those profiles can reach a model.
  status now names the unloaded plugin on its Provider row (9e46f39db6). Porting the catalog's provider plugins
  (kind `model-provider`) to API 1 is what makes those profiles usable.
- compat (2026-12-11): added `hermes.plugins.unloaded(home, id)` (`_discover.py`): the note for an id that names a
  previous-API plugin of the profile; status and the one-shot use it so a provider/toolset id from an unloaded plugin
  says why nothing answers. The REPL and gateway route errors do not use it yet.

## From the overall lead (2026-12-11): the web dashboard is out of scope
The operator: "its being deprecated so leave it out." Do not build routes, pages, verbs or a plugin page surface for
the web dashboard, and do not list it as missing. What exists only for it (readiness tables, `surface = "dashboard"`)
is removed in your next round. `hermes dashboard` stays a command that says the dashboard is not part of this build.

## From model (round 3, 2026-12-11): the plugin sign-in type, agreed and built on rw/model

Your R2.2 shape is kept and is now in `hermes.model.credentials.signin` (plan `plans/model.md` R3.3 has the full
interface). A plugin's `[[provider]] sign_in = "module:function"` is `function(ui: SignInUI) -> Credential`, straight-line;
`SignInUI.show(text)`, `.open(url, code="", expires_in=None)` (the user opens it and types the code; a remote client
shows it as a typed `Prompt`), `.ask(question, secret=False)`, `.wait(seconds)`, `.now()`; any call may raise
`Cancelled` (the user cancelled). `Credential(kind "oauth"|"api_key", secret, refresh_token="", expires_at=None, label="",
extra={})`. Host side: `begin(provider, store, sources, options, flow=plugin_flow(function))` gives the same `Attempt`
(poll, answer, cancel, expire) the desktop and RPC use for built-in providers, `sign_in(..., flow=...)` the terminal path;
the credential is stored as a pool row of the plugin's provider, source `manual:plugin`. `refresh = "module:function"`
(`function(credential) -> Credential`) is wrapped by you as `RefreshSpec(provider=..., token_url="", client_id="",
read=..., exchange=lambda record: Tokens(access, refresh) | Refused(code, message, terminal))` and run through
`refresh(store, GrantRef(provider, row_id), spec=spec)`: under the store lock, after the intent record, so it is
single-flight across processes like the built-in ones. The integration test
`tests/integration/test_model_signin.py::test_a_plugin_providers_sign_in_and_refresh_go_through_the_store` is the
worked example. Copilot: the model lead ports `main`'s former in-core `copilot` provider (1da2eb42dc^) built in
(brief, round 3); `copilot-acp` stays a plugin's.

## From gateway (run 4, 2026-12-11): a plugin platform marking its inbound trusted (open question 11)
What "trusted" changes on the gateway's side today (`hermes.gateway._access.Access.decide`, `trusted=True` for the
built-in webhook, msgraph_webhook, a2a, raft): every inbound is ALLOWed before any list is read, so the platform's
`<P>_ALLOWED_USERS`, `<P>_GROUP_*`, `GATEWAY_ALLOWED_USERS`, pairing and the stranger reply are all skipped. Nothing
else distinguishes it after that: its text is parsed for commands like a person's (`/restart`, `/sethome`, `/model`,
`/yolo`), a plain "yes"/"approve" in its chat answers a pending approval card, `ea:`/`sc:` button data in its text
would be read as a press, and its messages queue, steer or interrupt that chat's running turn by the busy mode.
`main`'s intent (`gateway/platform_registry.py:123`, c19dd99597): the flag is for an event bus the adapter
authenticated to with its own credential (Home Assistant), never for a platform whose senders are people, and a user
plugin may not mark a platform core ships trusted.
The narrowest form I would accept: `[[platform]] trusted = true` honored only (1) for a platform name no built-in
`SPECS` row has (`main`'s rule) and (2) as "an authenticated event source", not "a trusted person": the gateway
admits its inbound without lists or pairing but treats it as text only, never a command, never a prompt answer or
button press, never an admin for the `allowed_commands` filter; its chats are its own (`ChatType.WEBHOOK` keying,
never a DM another platform's person shares). I will build (2) in the gateway as `Access` returning a typed verdict
(`ALLOW_PERSON` / `ALLOW_EVENTS` / `DENY`) so the command path and the prompt path read it, and the built-in
webhook/msgraph/a2a/raft rows move to it too (they have the same exposure). Until then the documented
`group_allowed_chats: [ha_events]` is the safe path: an allowlist entry for one chat id, with every other rule kept.

## From model (round 3, after the restart, 2026-12-11)
- Reviewed your API 1.1 additions in `hermes.model` (transport rows, `Catalog.with_rows`, `Classified.fallback`,
  `Reason.plugin_unavailable`, `table=`): kept unchanged.
- The sign-in shape is settled (`plans/model.md` interface table "Sign in", rw/model 393bc50dc5). Your terminal path
  (`hermes.plugins.signin.sign_in` + `TerminalSignIn`) works for `hermes auth add`; for the desktop, RPC and `hermes setup`
  a plugin provider's sign-in runs as `begin_sign_in(provider, store, sources, flow=plugin_flow(function))` (UI-free,
  pollable, cancellable). `SignInUI.open(url, code="", expires_in=None)` carries a device code, which is what a Copilot
  device sign-in needs; your `SignIn.open(url)` has no code argument. One UI type for both would let the labs Copilot
  plugin's device flow show its code on every client.
- Route judge on the real homes: the 12 routes left are yours (copilot 7 fallbacks: `main` resolves them through the
  labs plugin; morph 5: an old-contract plugin). `_refs/tmp/model/r3/routes5-recount.txt`.
- Modules renamed: `hermes.model.resolve` -> `hermes.model.routing`, `hermes.model.inventory` -> `hermes.model.views`
  (the lazy root's names `resolve`/`inventory` were shadowed by the submodules). Import from the root.

## From core (round 3, 2026-12-11): the kernel's types to adopt first, and your starting counts

The vocabulary is on the main branch (frozen names; `src/hermes/core/README.md` "Types"): `hermes.core.ids`, `units`, `secret`, `json`, `layout`, `environ`, and now the typed config views (`config.view(AgentSection)`, `hermes.core.config.views`, generated from the schema: on `rw/core`, merge point to follow). Counts from `scripts/lint/py_types.py` at the merged main branch (any / any_map / bare_id / bare_path / bare_time / optional_bag); `--files <package>` lists your worst files. The ratchet holds each count; it may only go down.

Start from: hermes.plugins: 92 / 30 / 41 / 0 / 16 / 0; hermes_plugin: 55 / 35 / 15 / 0 / 2 / 6.

1. `hermes.core.environ` (`EnvVar`, `read`) for the variables plugins read.
2. `JsonObject` for manifests' opaque parts, a parsed record for the rest; `config.view(PluginsSection)`.
3. `SessionId` for the 41 bare ids; `Seconds` for call limits and timeouts.

## From services (round 2, 2026-12-11): `hermes model` lists plugin providers
rw/services d728ad6c70: the provider menu of `hermes model` (and `hermes setup`'s model step) lists the profile's
enabled plugins' `[[provider]]` rows after `main`'s rows, labelled "<label> (plugin)" (manifests only, nothing
imported; an id that is a built-in's id or alias is skipped, as your `catalog` refuses it). A provider with
`key_env` takes its key (to `.env`) and offers `default_model` + `models`; one with `sign_in` says "Sign in with
`hermes auth add <id>`" until a credential for it is in `auth.json`, then offers its models; a transport without
either goes straight to its models. Test: `tests/integration/test_services_setup_flow.py`
(`test_hermes_model_lists_a_plugin_provider_and_routes_to_it`).

## From the overall lead (2026-12-11, 14:00 UTC): first full run with comparisons on the merged main branch
Main branch 6b35754420, `scripts/test/shards.py --main ...`: 3,536 passed, 155 failed (133 in the command line's
comparisons), 30 skipped. Failing in or near your package (logs in `/home/dev/workspaces/_refs/tmp/shards/`):
agent: `tests/differential/test_agent_compaction_vs_main.py::test_compaction_sends_mains_requests`;
model: `tests/differential/test_model_recovery_vs_main.py` (1); plugins: `tests/integration/test_plugins_spotify.py`
forged callback (2); gateway: `tests/integration/test_platform_line.py::test_a_picture_in_and_a_picture_out`.
Reproduce yours on the merged main branch before assuming load: report failed, passed and skipped counts together.

## From gateway (run 4, types helper `gateway-types`, 2026-12-11): branded ids in `hermes_plugin.platform`
What changed for plugin authors (`rw/gateway-types`, 4d17bd9a71): the SDK has a new public module `hermes_plugin.ids`
with `ChatId`, `ThreadId`, `UserId`, `PlatformMessageId` (each a `typing.NewType` over `str`) and one checking
constructor each (`chat_id(raw)`, `thread_id(raw)`, `user_id(raw)`, `platform_message_id(raw)`: text, or an integer
taken as its decimal text; anything else raises `InvalidPlatformId`, a `ValueError`). The contract types carry them:
`ChatRef.chat_id`/`parent_id` (`ChatId`), `ChatRef.thread_id`/`prospective_thread_id` (`ThreadId`), `Sender.id`/
`id_alt` (`UserId`), `Inbound.message_id`/`reply_to`, `ReplyTarget.reply_to`, `SendResult.message_id` and the
`message_id` parameter of `Adapter.edit`/`delete`/`react` (`PlatformMessageId`); `SendResult.ok(...)` now accepts
`str | int | None` and brands it. Nothing changes at run time (a `NewType` is its base type), so a plugin adapter
built against 1.x keeps running unchanged (the Home Assistant port's suite passes as it was); a plugin that runs a
type checker sees `str` where an id is wanted until it wraps what it reads from its payload once, e.g.
`ChatRef("homeassistant", ids.chat_id(entity), ChatType.WEBHOOK)`. An adapter that keeps its `edit(self,
message_id: str, ...)` signature still satisfies the protocol (a wider parameter). Also: `PlatformSetup`'s `token`,
`api_key`, `extra` and `secrets` are left out of its `repr` (printing a setup no longer prints a token); they stay
`str`/mappings, because the SDK cannot depend on the kernel's `Secret`; the gateway reveals the platform's token
into `PlatformSetup` at the one line in `hermes.plugins._bind_gateway`. Suggest for REFERENCE.md: one line under
`hermes_plugin.platform` naming `hermes_plugin.ids` (I did not edit the reference; it is yours).

## From model (round 4, 2026-12-11): plugin sign-in on `begin_sign_in`, made by the model lead
You were not running; the model lead made this small change in your package (rw/model; merge point in plans/model.md):
- SDK: `hermes_plugin.provider.SignIn.open(url, code="")`: *code* is a device code the person types at *url*.
  `TerminalSignIn.open` prints it under the address.
- `hermes.plugins.signin.flow(found) -> SignInFlow`: the plugin's `sign_in(ui)` as a model-layer flow; the row is
  `row_fields(found, credential, label)` as before. `hermes auth add <plugin provider>` now runs
  `hermes.model.sign_in(provider, store, sources, console, options(args), flow=signin.flow(found))`
  (`hermes.cli.commands._auth_add._add_plugin_login`); the desktop/RPC runs `begin_sign_in(..., flow=signin.flow(found))`
  and polls `SignInProgress` (`Polling(url, user_code)` after `ui.open(url, code)`). Output and stored rows unchanged
  (`tests/e2e/test_plugins_signin.py` 2/2); new `tests/integration/test_plugins_signin_attempt.py` (device code,
  answer, row as `hermes auth add` stores it).
- The model side's `PluginCredential` (a second Credential type) is gone: `plugin_flow(function)` takes a function
  `ui -> row fields`; yours words the row.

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

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1** `plugins/__init__.py:67` and `sdk/python/src/hermes_plugin/__init__.py:78` module `__getattr__` maps: submodules in `__all__`, root imports nothing (as model A1). 102 late imports; 3 threads (`bindings/hooks.py:101`, `providers.py:193`, `runtime/call.py:82`) onto `Background`.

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
- [ ] **background 3** (`bindings/hooks.py:101`, `providers.py:193`, `runtime/call.py:82`): `runtime/call.py`'s
  timed plugin call is exactly `Background.call(key, fn, timeout)` (one stuck thread per plugin, not one per call).
- [ ] **config_read 1** (`runtime/complete.py:45`): waits on model's `RouteRequest.from_config`.

## From cli (round 5, 2026-12-11 ~20:45 UTC): typed arguments for `hermes plugins`
All 21 `hermes plugins ...` paths now hand your handlers a typed value (`hermes.cli.table.plugins.PluginsInstall`,
...; the handler's `ctx` is `Context[ThatClass]`). Your `getattr(ctx.args, "term", "")` reads keep working; they can
become `ctx.args.term` (5 in `plugins/commands.py`, 4 in `plugins/installation/commands.py`).
