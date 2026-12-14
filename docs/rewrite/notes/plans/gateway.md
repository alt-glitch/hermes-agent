# Plan: gateway (`hermes.gateway`)

Lead id `gateway`. Worktree `/home/dev/workspaces/_refs/wt2/gateway`, branch `rw/gateway`, wrapper
`/home/dev/workspaces/_refs/wt2/gateway.sh`. Brief: `notes/briefs/FRESH.md` + COMMON.md. Scratch:
`/home/dev/workspaces/_refs/tmp/gateway/` (specs of `main` in `spec/`, broken variants in `broken/`).
I own `src/hermes/gateway/` and `tests/**/test_gateway_*.py`. The `platforms` lead writes the adapters
under `src/hermes/gateway/platforms/` against the contract below. Budget: 80k lines with all adapters;
runtime without adapters well under 20k.

## Run 5 (2026-12-11 evening, from main branch 3cf8272b95): the operator's new rules applied to the gateway

Order (kickoff): 1 type debts + typed platform payloads; 2 Telegram on python-telegram-bot (needs `rw/deps-all`'s
httpx pin on the main branch first); 3 parity by the ledger (helper `gateway-parity`: table-driven capability harness,
`plans/gateway-parity.md`), then absent API rows, cron's local lane + `attach_to_session`, `/model`, `/status` context,
disk full, served profiles' config upgrade; 4 chat renderers of product values (Process first); 5 proof (5 replayed
fixes per area, 3 shuffled runs, branch coverage).

**Merge points:**
- **3d5c0d03eb (`rw/gateway`), item 1 + item 2**: type counts for `hermes.gateway` at or under the baseline (any_map
  400/427, bare_path 37/38, bare_time 43/49, optional_bag 13/13, brand_call 0/12); Telegram on python-telegram-bot;
  cron's local lane; renderers (Process); served profiles' config upgrade; API fixes (session id guard, masked errors,
  failed turn answered). Suites (gateway property/integration/e2e/differential + cron-gateway e2e, `HERMES_MAIN` set):
  294 run, 1 failure (platform-switch judge reading the old client's error text, fixed in 3d5c0d03eb, green alone),
  2 skipped (`_refs/tmp/gateway/r5/suite-mp1.txt`). The main branch's `rw/deps-all` was not merged yet: relock
  `uv.lock` when merging it (httpx 0.28.1 on both sides).

Progress:
- 3cf8272b95 merged (clean). Type counts before (vs baseline): any_map 448/427, bare_path 43/38, bare_time 51/49,
  optional_bag 15/13, brand_call 17/12. Site lister: `_refs/tmp/gateway/r5/sites.py <repo> hermes.gateway [kind]`.
- 150101d42f session ids typed from the edge (`Route.session: SessionId`, feeds, API, Bot Chat); rpc's `SessionId`/
  `TurnId` are now the kernel's brands (product's change 2 for those two; wire regenerated, only docstrings moved);
  `api/client_ids.client_session_id` = one parser of a client's session id (main ea1372d2af: chat completions took
  `X-Hermes-Session-Id` unchecked: `../x` reached the session store; e2e
  `test_a_session_id_that_could_name_a_file_outside_the_sessions_directory_is_refused`); `Patch.flags`;
  `ProfileRoute.conditions` (`InServer|InChat|InThread|FromUser`). brand_call 17->0, optional_bag 15->13.
- 3dba8474fd Seconds at the ledger's age / link wait; Bot Chat cwd a Path. bare_time 51->46, bare_path 43->39.
- 74535a169c API bodies as `JsonObject`/`JsonMapping`; `_usage` reads rpc's `Usage` (was getattr). any_map 448->427.
  Left: bare_path 39 > 38 (Telegram's hand-written client deletion takes 2).
- Helper `gateway-parity` started (~19:30): `rw/gateway-parity`, notes `plans/gateway-parity.md`.
- aa5daab9c4/eab174ed42 cron's `local` lane (`bots/local_chat.py`: a note row, `internal_notification`, written
  under `Live.exclusive`, once per run by uid; `SessionStore.append_once`; `rpc.host` exports `Busy`, `message_of`;
  e2e `test_cron_gateway_bots.py::test_a_result_for_a_desktop_chat_is_filed_there_as_a_note_not_a_turn`).
- 7c95c44627/035448bbd3 renderers: `delivery/render.py` (Process: `process_finished`, `process_running`,
  `process_notices`), byte-equal to main over 400 cases (`test_gateway_render_vs_main.py`); feed says it for a
  notify-false process. Location written to `plans/product.md` ("From gateway (round 5)").
- b688c615b4 served profiles' config upgrade: `Options.upgrade` handed in by `hermes.cli.commands.gateway_run`
  (gateway may not import services); integration test in `test_gateway_profiles.py`; REASONS row.
- c987a1dd7d API: agent errors masked (main dbbd1d0f48); a failed turn's chat completion hung forever (newline in
  `X-Hermes-Error`), fixed. Still different from main: main answers a failed turn with no text 502
  `agent_incomplete`; here 200 with "The model call failed: ..." (not fixed yet).
- 3720a75493 Telegram on python-telegram-bot 22.8 (`telegram` extra, httpx 0.28.1 locked by its range; relock on
  the deps-all merge). bot_api.py deleted (139 lines); `__init__.py` 314 -> 460 (typed decode from `Update`, one
  explicit upload per kind); net +7 lines in the package. Our own polling kept (ack after admission). Stand-in
  made faithful (HTTP error status, full Message results, form/multipart bodies, percent-encoded file paths).
  Comparisons with main before/after: telegram render differential + integration + format property + main-home
  judge: 128 passed before, all passed after. Boot to "telegram connected" on the stand-in, 5 runs each
  (`_refs/tmp/gateway/r5/tgbench/`): before 376 ms (366-386, load 4-7), after 757 ms (602-960, load 17-21: helper's
  suites ran); idle RSS 54.6 MB -> 79.3 MB, 5 threads both, CPU 0.01-0.03 -> 0.04 s/20 s. What limits it: the
  library's import (telegram + httpx) at platform start; a gateway without Telegram imports none of it.
  Type counts after: any_map 400/427, bare_path 37/38, bare_time 43/49, optional_bag 13/13, brand_call 0/12: PASS.
- 383057776b ledger reader: `/api/sessions`' 11 segment-matched routes now seen (were "absent").
- Replays (`_refs/tmp/gateway/r5/replay/`, `replay.py cases.json`): all 10 RED, tree clean after. Telegram:
  91bc822330 (rejected token terminal), 41d9d08078 (topic gone -> chat), b8241e3453 (base_url without /bot),
  7ac9088d5c (retry_after waited out; test strengthened in 4f8329d77b after the first replay was not caught),
  55c70f3508 (plain-text fallback). API: ea1372d2af, dbbd1d0f48, a04854800f, 683059feb5, 8ea017713f.
- Absent API rows, design for the next pass: one route table (`api/routes.py`: `Route(method, pattern, handler)`)
  that the dispatcher and the ledger both read, replacing the `match`/`startswith` dispatch; then `/api/jobs` (8
  routes over `hermes.cron`'s store with main's validation texts), `/api/cron/fire`, `/v1/capabilities`,
  `/v1/skills`, `/v1/toolsets`, `/api/model/options`, `/v1/runs/{}/approval|clarify|steer|resolve-unknown`;
  `room-members` waits for the rooms driver. Also main answers a failed turn with no text 502 `agent_incomplete`.
- Not done yet: `attach_to_session` (needs cron to decide eligibility: design = cron calls a `Courier.mirror(target,
  text, report)` after a delivered chat send for a mirror-eligible target; the gateway finds the route by origin and
  appends `[Cron delivery: <name>]\n<text>` as a user row, as `main`'s `mirror_to_session`); disk full; `/model`;
  `/status` context line.

## Run 4 (2026-12-11, from 59798bfea8): close what others and run 3 left, so a bot user loses nothing

**Merge points:**
- **bee44d098a (`rw/gateway`), item 1 less the non-chat cron targets**: `gateway.profile_routes`, notices in chats
  (review line), redirect + pictures, the cron host (`hermes.gateway.scheduler`, one per served profile, in `gateway
  status`; webhook `cron_job` routes fire a job), `hermes.gateway.start_if_installed` / `restart_running` (rules in
  plans/cli.md "From gateway (run 4)"; the services bridge's restart, crossing tested in its sandbox), `/api/sessions`
  (11 routes, differential vs `main`). Green at this head: gateway + platform + rpc + cron e2e suites
  (`_refs/tmp/gateway/r4/shards-pre.txt`: 2 failures, both test-side and fixed in bee44d098a, re-run green) and every
  gateway/platform differential vs `main` (`r4/shards-diff.txt`, EXIT 0). Not in it: `inbox`, `room:`, `bot-chat`
  delivery targets (helper gateway-bots, next merge point). Main branch not yet merged into it (next commit).
- **99155bb960 (`rw/gateway`), main branch 6b35754420 merged + robustness + compat's fixes + slash gating**: compat-d's
  platform switch (`enabled` rule, `plugins.disabled`), webhook routes at start; each platform's state with why in
  `gateway_state.json`, fatal ones kept at stop (`gateway status` lists them as `main`); one supervisor (backoff 1-60 s
  with jitter, one log line per outage); a reply waits over an outage; replies keep order per chat; ledger ages on the
  monotonic clock; `allow_admin_from`/`user_allowed_commands` gating (differential vs `main`). Green: gateway, cron,
  platform, rpc suites with every differential vs `main` (`r4/shards-mp2.txt`: one failure, WhatsApp's bridge port
  taken by a parallel shard, green alone). Base failure (also on the main branch): `test_rpc_acp.py::test_cancel_during_a_slow_step_answers_cancelled` (flaky there).
- **5243274dcc (`rw/gateway`), item 1 complete**: the above + the non-chat cron targets (`bot-chat[:profile]`, `inbox`,
  `room:`; `hermes.gateway.bots`, edits in cron/rpc/agent/store listed in `plans/gateway-bots.md`), a new conversation's
  writes ordered after the old one's (1f825bc6bf), Matrix maths token kept as text. Suites with every differential vs
  `main` (`r4/shards-mp4.txt`, load 17-40): two timing failures under load (Discord's typing call, Slack's thread
  follow after restart), both green alone (`/tmp`-free re-run: rc 0); everything else green.
- **7c81afd16e (`rw/gateway`), + item 5's types**: platform credentials as `Secret` (masked in logs, state and status),
  branded chat/thread/user/platform-message ids in the SDK (`hermes_plugin.ids`), typed `GatewaySettings` for the
  commands. Suites with every differential vs `main` (`r4/shards-mp5.txt`): one failure, the main-home judge's own
  Slack reader holding a plain token, fixed in 7c81afd16e and green alone; everything else green.
- **Not done (run 4)**: the relay; `pm`'s bot mode and multi-bot routing; the rooms driver (only cron's post into a
  room is built); `/model` and the `/status` context line in chats (needs the session's last prompt tokens);
  the full-disk condition (item 4: an admission that cannot be written raises, the adapter does not ack and the
  platform redelivers, but the user is not told as `main` tells them); `inbox` for a run without a session (`main`
  sends it to the origin chat); `/help` filtered to what a non-admin may run; WhatsApp's LID-to-phone admin match;
  config upgrade of served (non-launch) profiles (compat's call, on `rw/compat` only); `main`'s webhook mirrored to
  every served profile (compat's note); the structure codemod (its conversion commit is not on the main branch yet;
  my grouping is in `layout.toml`); `dict[str, Any]` in adapters' payload parsing (306, unchanged).

**Restated.** The gateway is the process a person who runs Hermes as a bot depends on: it must (1) put each chat in
the profile and conversation `main` put it in (`gateway.profile_routes` re-homes a chat into another served profile),
show what `main` showed in the chat (redirect acks, images reaching the model, the "💾 Self-improvement review" line
after the reply), run that profile's cron jobs while it is up and deliver them where `main` could (home channels,
`origin`, `inbox`, `room:`, bot-chat, webhook-fired jobs), and come up on demand when something needs it (cron jobs,
`hermes import`, the desktop), and be restartable after `hermes update` crosses from `main`; (2) serve the
`/api/sessions` routes, relay, bots and rooms, the non-admin command filter and every registry command in a chat;
(3) say what "trusted" inbound may mean for a plugin platform; (4) survive a flapping platform, 20 configured / 3
reachable, a full disk, a clock jump, a send slower than the next turn; (5) take a package shape by domain and typed
boundaries. It must never: answer in the wrong profile or conversation, run a job twice or deliver it twice, start a
gateway where `main` would not (no unit installed, a stopped service the user stopped), or hot-loop on a dead platform.
Hard: profile routing changes which home's state, secrets, allowlist and keys a message uses after the adapter
(owned by the launch profile) received it; cron runs on its own thread and must not outlive its profile.

**Order and owners.** Item 1 myself (profile routes, notices, cron hosting + targets + webhook fire, on-demand start,
restart after the crossing, redirect/images confirmation). Helpers (opus, high; own branches from `rw/gateway`; each
writes its slice notes in `plans/gateway-<slice>.md`): `gateway-api` (`/api/sessions` + the differential harness vs
`main`'s API server), `gateway-robust` (item 4 robustness), a third later (relay or bots/rooms, after the first two
report). Items 3 and 5 (writing) myself; types work after item 1.

**Progress (run 4).** Merged 59798bfea8 (fast-forward), `uv sync --all-packages`. Base suites (gateway integration,
e2e, property) green except one flaky teardown of `test_gateway_session.py` (sent-but-never-ran under load,
"Failed to reproduce": `_refs/tmp/gateway/r4/base-suites.txt`; to look at). Item 1 so far: 1fcda12e01
`profile_routes` (+`ChatRef.parent_id` in the SDK, Discord threads; differential 500 cases vs `main`'s matcher;
integration on the real host; broken `broken/run4/profile-routes-ignored.txt`); be69ba3217 notices in chats (review
line after the answer, warnings unless `display.suppress_warning_notifications`, compaction only with
`compression.progress_notices`; broken `notice-ignored.txt`); a6fb85f321 redirect + pictures on Telegram/Discord
shapes, a picture mid-turn interrupts (never redirected: `main` run_busy.py:871; broken `photo-redirected.txt`).
Then (before the 09:45 stop): 27671dc9db cron host (`scheduler.py`, one per served profile, in `gateway status`;
webhook `cron_job` routes fire a job); 1c509a06f5 `start_if_installed`/`restart_running`; 189b4ea8d3 (+merge 4c52dbaf4c)
`/api/sessions` from helper gateway-api; d106ba027d trusted inbound as events, the crossing restart in the services
sandbox (`_refs/tmp/gateway/r4/crossing.txt` EXIT 0); 1d7f3212b4 deleted session's route spent; c76d9a023b REASONS.
Resume (12:05): suites on c76d9a023b running (`r4/shards-pre.txt`); helpers gateway-bots and gateway-robust left
only wip drafts; compat-d's gateway fixes to take in here. 12:10 suites at c76d9a023b green bar 2 test-side failures
(fixed bee44d098a); differentials vs `main` green (`r4/shards-diff.txt`; set `HERMES_BASELINE` to the baseline env's
venv python through `_refs/b.sh`, else they skip). Merge point written. 346c9774df merged the main branch 6b35754420
(clean; nothing of `main`'s since 59798bfea8 touched `hermes.gateway`; plugins' route-error naming happens in
`agent._open` and reaches chats as the route error's text: reviewed, nothing to change; services' bridge calls
`hermes gateway restart` as agreed). b9e59f089b..d6c1ff9c40 compat-d's three gateway commits taken; 82f6d60b86
the supervisor in one place (compat-d's state+why draft + gateway-robust's Backoff/Link; broken
`broken/run4/platform-down-forgotten-at-stop.txt`). Grouping for the structure codemod written in plans/structure.md.
Decisions on the drafts: gateway-bots (non-chat cron targets, item 1) to one new helper with the brief
`briefs/fresh/gateway-bots-r4b.md`; gateway-robust's rest (egress hold over an outage, ledger ages on the monotonic
clock, loopback drops, 4 test files) continued by me.
12:20-13:05: robust slice on `rw/gateway-robust` (c0840774a1, def102a149): taken from the draft, fixed (one warning per
outage also for adapters whose connect asks nothing, ntfy; buzz needs its CLI so the fleet uses BlueBubbles; the status
lists only fatal platforms, as `main`), a long-outage example added because the hypothesis machine never held an outage
longer than a write's retries. Broken variants (`broken/run4/`): `outage-never-seen.txt`, `ledger-wall-clock.txt`,
`replies-overtake.txt`, `fleet-log-every-retry.txt`. Suites on that branch running (`r4/shards-robust.txt`).
2b82f8ce82 state before its log line (email's fatal race under load); session machine teardown waits for an in-flight
resend (the old flaky "sent-but-never-ran"). cd0f77bea8 slash gating (`allow_admin_from`, `user_allowed_commands`),
differential 600 cases vs `main`'s own gate. Helper gateway-bots running (brief `briefs/fresh/gateway-bots-r4b.md`).
Base failure, one line: `tests/e2e/test_rpc_acp.py::test_cancel_during_a_slow_step_answers_cancelled` fails on the main
branch too (72e64ac817).
Not yet: full disk (item 4); config upgrade of served profiles (compat's call `hermes.services.config_upgrade.on_start`
is on `rw/compat` only, fd923aea24: take when it reaches the main branch).
13:20: merge point 99155bb960 recorded. 3630fa4777 merged helper gateway-bots (`bot-chat[:profile]`, `inbox`,
`room:` cron targets in `hermes.gateway.bots`; e2e, once-property with broken `delivery-id-nonce`, differential vs
`main`'s stored rows; its edits in cron/rpc/agent/store listed in `plans/gateway-bots.md`); its `scripts/test/shards.py`
edit reverted (main's file). REASONS rows for its differences; notes written to `plans/store.md` (unread NULL vs 0.0)
and `plans/cron.md` (no secret redaction on deliveries; `inbox` without a session). Helper gateway-types started
(brief `briefs/fresh/gateway-types-r4.md`: platform tokens as `Secret`, branded chat/thread/user/message ids in the
SDK's contract types, typed config at assembly). Suites after the bots merge (`r4/shards-mp3.txt`, load 40, 1293 s):
3 failures, each fixed: 1f825bc6bf a real ordering bug (after `/new`, the new conversation's answer overtook the old
one's answer queued behind a slow send; pinned as an `@example`, broken `new-conversation-overtakes.txt`);
5243274dcc Matrix's maths token quoted in a reply became maths (GD-02, the platform property's own counterexample) and
the redelivery e2e's interrupt ack under load. Boot and idle measured (Measurements). Suites at 5243274dcc running
(`r4/shards-mp4.txt`).
14:30 merge point 5243274dcc recorded. 621b607d8a merged helper gateway-types (platform credentials `Secret` until the
wire and masked in every logged/stored reason; `ChatId`/`ThreadId`/`UserId`/`PlatformMessageId` in the SDK's
`hermes_plugin.ids`, branded once in each adapter; `GatewaySettings` parses what the commands read; judges
`tests/integration/test_gateway_token_hidden.py`, `tests/property/test_gateway_secret.py`, broken variants in
`_refs/tmp/gateway-types/broken/`; note to plugins in `plans/plugins.md`). Suites on the merge running
(`r4/shards-mp5.txt`). Flaky, not mine to fix this round: `test_gateway_main_home.py` (the home `main` builds sometimes
holds two routes for one chat; found by gateway-types).

## Interface table: the adapter contract (platforms lead codes against this)

**Run 3, item 1 (session identity) done and green: `rw/gateway` can be merged at 1c49741689 (also carries the seed
fix and most platform needs; integration, property and differential suites for gateway/platform/rpc pass there).**

**Contract types final for the platforms lead at 7fb3541acc (`rw/gateway`): `types.py`, `adapter.py`, `config.py`, `keys.py` and the `platforms` registry shape below; later changes only add optional fields with defaults.**

Import from the package root: `from hermes.gateway import ...`. All values are frozen.

| Name | One line |
|---|---|
| `ChatRef(platform, chat_id, chat_type, thread_id=None, scope_id=None, prospective_thread_id=None, shared=False, name=None, topic=None)` | Where a message lives. `chat_id` canonical (the adapter folds aliases first). `scope_id` = Slack team. `prospective_thread_id` = the thread a channel message will be answered in (Discord auto-thread). `shared` = one session for everyone in the chat. |
| `ChatType` (`dm`, `group`, `channel`, `thread`) | `main`'s `chat_type` strings. |
| `Sender(id, name=None, id_alt=None, is_bot=False)` | Who wrote it; `id_alt` is preferred for keying when set. |
| `Inbound(chat, sender, message_id, text, at, edit=0, media=(), reply_to=None, reply_text=None, addressed=True)` | One platform message. `(chat_id, message_id, edit)` per (platform, bot) is the durable dedupe key. `at` = the platform's timestamp. `addressed` = DM, mention, reply to the bot, or command. |
| `MediaRef(kind, ref, mime, name, size, duration=None)`, `MediaKind` | An inbound file, fetched lazily through `Adapter.fetch`; `duration` in seconds for voice/audio/video when the platform says. |
| `ReplyTarget(chat, reply_to=None)` | Where every write caused by one inbound goes (fixed at admission, GD-15). |
| `Outbound(target, text="", key="", buttons=(), file=None, silent=False)` | One platform message: Markdown already cut to fit; the adapter renders it. `key` identifies the write for `resolve`. `buttons: Buttons` = rows of buttons. |
| `Button(label, data)`, `Buttons = tuple[tuple[Button, ...], ...]`, `OutFile(path, kind, caption)` | Inline button (pressed = an `Inbound` whose text is `data`; the adapter acknowledges the press itself); rows top to bottom; a local file to send. |
| `SendResult(outcome, message_id, error, retry_after, gone)`; `Outcome` (`ok`, `refused`, `unknown`) | The fate of one write. `unknown` = may have landed (timeout after the request left). `gone` = the chat can never be written again. Constructors `SendResult.ok/refused/unknown`. |
| `Wait.parse(raw, cap=3600) -> Wait \| None` | The one parser for a platform's wait hint: finite, in [0, cap], never raises (GD-12). |
| `AdapterCaps(max_len, length=CHARS, edit, delete, typing, typing_every=4.0, reactions, threads, buttons, files, resolves, max_parts=20, settle=None, drafts=False, command_prefix="/")`; `Length` (`chars`, `utf16`) | What the adapter can do, as data. `settle`: hold and join rapid messages (Telegram: a client splits long pastes); `drafts`: `Adapter.draft` streams a draft; `command_prefix`: `!` where `/` is the platform's. |
| `Settle(fast=0.18, fast_len=320, short=0.24, short_len=1024, long=1.5, split=2.0, split_len=4000)`, `.wait(total, last)` | How long a burst of one sender's messages waits after its last part before it becomes one turn. |
| `Identity(id, name)` | Who `connect` found we are; keys the token lock and the inbound ledger. |
| `Adapter` (Protocol) | `caps`; `async connect() -> Identity`; `async listen(sink)`; `render(text) -> str` (pure: Markdown to the platform's markup; the gateway measures parts with it); `async send(out) -> SendResult`; `async draft(target, draft, text) -> SendResult` (only with `caps.drafts`; REFUSED where the chat shows none, e.g. Telegram groups); `async edit(message_id, out) -> SendResult`; `async delete(chat, message_id) -> bool`; `async typing(chat)`; `async react(chat, message_id, emoji \| None)`; `async fetch(media, limit) -> bytes`; `async resolve(out) -> SendResult`; `async register(commands)`; `async close()`. Rules in `adapter.py`'s docstring: await the sink before acking; one write per `send`, never retry; "not modified" edit = OK; `Fatal` for unfixable. Examples: `platforms/loopback.py` (in-process, a chat log, scripted write fates), `platforms/telegram/`. |
| `Sink = Callable[[Inbound], Awaitable[None]]` | Returns once the inbound is durably admitted or dropped. |
| `Fatal`, `Command(name, description)` | Unfixable failure; a command-menu entry. |
| `PlatformSpec(name, label, factory="module:fn", env_prefix, env=(), extra=None, tier="high", display={}, home_env=None, allowlist_silences_pairing=False)`, `.load()` | A platform as data; the module is imported only when configured; a missing SDK is `Fatal` naming the `pm` extra. `tier`/`display`: `main`'s `display_tier` (`high`, `medium`, `low`, `minimal`) and `display_overrides` (`{"tool_progress": "off"}`); `home_env`: the home-channel variable when not `<PREFIX>_HOME_CHANNEL`. Registry: `hermes.gateway.platforms.SPECS`. |
| factory `create(settings: PlatformSettings, home: Home) -> Adapter` | How the gateway builds an adapter. |
| `PlatformSettings(name, enabled, token, api_key, home_channel, reply_to_mode, restart_notice, typing, typing_text, extra, secrets)`, `.env(name)` | One platform's settings for one profile; `secrets` = the profile's `.env` over the process environment, so adapters never read `os.environ`. |
| `HomeChannel(chat_id, thread_id, name)` | Where notices go. |
| `KeyPolicy(group_per_user=True, thread_per_user=False)`, `session_key(chat, sender, policy, profile) -> str` | `main`'s stored key byte for byte for every id, `:` and `%` included (600/600 generated cases vs `main`). A label where resolution starts, not an identity: never parsed back. |
| `Address`, `address(chat, sender, policy)` (`hermes.gateway.keys`) | Run 3: a conversation's identity (slot, Slack team, chat, thread, participant) as a frozen record; `.label(profile)` = `session_key`. The route store (`_routing.Router.resolve`) maps an address to its label: `main`'s, or `<label>#n` when another chat's stored origin holds it (GD-03). |
| `ChatType.ROOM`, `ChatType.WEBHOOK` | Run 3: LINE rooms and webhook/Graph deliveries key as `main` keyed them. |

The gateway owns, once for every adapter: chunking and rendering budget, retry-after, typing cadence
(and `typing_indicator: false`), reconnect supervision with backoff, bursts (settle and busy debounce), streaming
previews (drafts or edits), tool-progress lines and display tiers, media download and cache, the durable inbound
ledger, the outbound write log, the token lock, authorization, pairing, slash commands, one process for every profile.

Other surfaces: `hermes.gateway.pairing.PairingStore(home_path)` (`is_approved`, `request`, `approve`, `revoke`,
`pending`, `approved`, `clear_pending`); `hermes.gateway.commands` (the cli rows `gateway run/stop/status/start/
restart/install/uninstall/list` and `pairing ...`); `python -m hermes.gateway [--replace] [-v] [--planned-stop]`.

Bug classes and their judges: GD-01/02 `test_gateway_telegram_format.py`; GD-03 `test_gateway_keys.py` + differential;
GD-04/05/08/09/10/11/16 `test_gateway_session.py`; GD-06/07 `test_gateway_egress.py`; GD-12 `test_gateway_wait.py`;
GD-13 `test_gateway_token_lock.py`; GD-14 `test_gateway_access.py`; GD-15 by construction (`ReplyTarget` fixed at
admission; topic routing in the Telegram integration test); T5/T9 are rpc's (`test_rpc_event_order.py`,
`test_rpc_turn_claim.py`) on the machinery the gateway reuses; T6 is client-side (desktop).

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | One process per root, launched from the default profile, serves every live profile (`_host.Host`, `main`'s `multiplex_profiles`): one `Scope` per profile with its own home, secrets, config, `state.db`, rpc server (its endpoint recorded in that profile's home), adapters and ledger, all passed as values (GD-16). Shared: the process lock and `gateway_state.json` in the root, the route table in the root's `state.db` (scope `<root>/sessions`, where `main` kept it), one API listener (`/p/<profile>/`). Turns go through `hermes.rpc`'s live registry. A named profile's `run` attaches or is refused (78) unless `--force`/`gateway.standalone`; `stop/start/restart` park/unpark/restart it inside the host (a `gateway.parked` / `gateway.restart` file the host watches each second). | `main` (spec `_refs/tmp/gateway/spec/multiplex.md`, ed703493da "one gateway per host is the only supported topology"); run 1's one-process-per-profile changed what multi-profile users get. |
| D2 | Dedupe is one durable ledger, `<home>/gateway/ledger.db` (`inbound` keyed (platform, bot, chat, message, edit)), written before the sink returns. | GD-04/GD-11, `InboundDedupeNew.tla`. `state.db`'s schema is a contract, so not there. |
| D3 | Run 3 (replaces "ids with `:`/`%` escaped"): a conversation's identity is its `keys.Address`; its label is `main`'s raw join byte for byte; `Router.resolve` compares the origin stored under a label with the chat asking and gives a proven newcomer `<label>#n`. Delivery never parses a label (routes are stored as `ChatRef`). | GD-03 by construction and users' data both (slice 9). The escape had kept every Matrix, Signal-group, SimpleX-group and Teams user out of their conversations. |
| D4 | Adapters only translate; caps are data; chunking/rendering budget, retries, typing, reconnect in the gateway. | GD-01/07/12, survey §5 item 4. |
| D5 | Telegram speaks the Bot API with the standard library (no `python-telegram-bot`). | The API is plain HTTPS JSON; a local stand-in serves it in tests; no SDK import at boot. |
| D6 | Busy modes ride the live registry: `queue` = next turn (a burst within 0.35 s idle / 1 s cap is one turn, `_burst`); `steer` = joins the running turn at its next tool boundary; `interrupt` = `Job.redirect` hands the text to the running turn (`main`'s redirect, ack "↪ Redirected current run…", the reply quotes the new message), else the turn stops and the message runs next ("⚡ Interrupting…"). | One session machine. `Session.redirect(text, uid=)` is asked of the agent lead (plans/agent.md); rpc's `AgentEngine` wires it when the session has it. |
| D7 | `gateway ensure` / `attach --start` spawn the gateway (`python -m hermes.gateway`), not a bare rpc server. | One process per profile serves the desktop and the chat platforms. |
| D8 | A chat's output is one `Feed` per session on the loop, fed by a typed rpc observer in seq order; acks and command replies go through the same queue; a `turn.stopping` fences every later event of that turn. | GD-09 by construction (`formal/gateway_session` rule 2): the stop reply is queued after the fence. |
| D10 | A text message keeps its `Inbound` in the ledger until its turn starts (`Ledger.started`); a held burst or an input queued only in rpc memory (a session not stored yet) is sent again at the next start (`Runtime.replay`); rpc recognises a resend by request id. | Found by the burst rule of the session state machine: messages queued behind a first turn that never stored its session were lost at a restart. |
| D11 | Telegram keeps HTML: `_format.to_html` applies `main`'s MarkdownV2 rules and parses (TDLib's parser, `tests/differential/telegram_parse.py`) to the same text and entities as `main`'s MarkdownV2 on 114 of 115 corpus replies; the one left is GD-02 (`main` refused its own markup). | `_refs/tmp/gateway/tgfmt/RESULT.md`; commits 114cb246c7, 35158f849e. |
| D12 | Slash commands: the registry is the cli lead's `hermes.cli.slash`, which gateway and rpc may not import (layer table); asked to move it down (plans/cli.md "Asked by gateway"). Until then the gateway answers the commands it owns in `main`'s words. | One registry, no second table. |
| D9 | The reply write log (`_egress.Reply`) lives in memory: one `Part` per platform message with its outcome; a retry resumes at the first part that is not OK; an unknown send is settled by `resolve` where the platform can, else later copies are marked "(possible duplicate)". | GD-06/GD-07; a reply in flight at a crash is not resumed (its turn's outcome is unknown), so durability buys nothing. |

## Slices

| # | Slice | Judge | Budget | Commit |
|---|---|---|---|---|
| 1 | adapter contract and types, session key, `Wait` | GD-03 + GD-12 properties (broken variants fail: `_refs/tmp/gateway/broken/gd03.txt`, `gd12.txt`); keys vs `main` 600/600 | 600 | 5bc6451838 |
| 2 | process lifecycle: `gateway run` (lock, pid/state records, ready line, signals, exit codes 0/1/75/78, systemd notify), `status`, `stop`, `--replace`, ensure/attach start the gateway | `tests/integration/test_gateway_lifecycle.py` (7, the real process) | 2,000 | 0215e38b4b, 60e81a0dcf, 9b71188ab9 |
| 3 | inbound -> turn -> outbound on loopback + fake model: ledger, router (main's `gateway_routing`), feeds, egress write log, busy modes, `/stop` `/new` `/queue` `/steer`, approval/clarify answers by text | `tests/property/test_gateway_session.py` (two profiles, restart + replay; broken: `gd04.txt`, `gd09.txt`), `test_gateway_egress.py` (`gd07.txt`), `tests/e2e/test_gateway_loopback.py` (5) | 3,500 | 0215e38b4b, c7558c537a, 6da9e4fca7, d91b1e44d9 |
| 4 | OpenAI-compatible API server (health, models, chat completions plain/streamed with tool progress and keepalive, sessions by `X-Hermes-Session-Id`, `Idempotency-Key`, Responses plain/streamed/stored/deleted, 401/429) | `tests/e2e/test_gateway_api.py` (6, vs `main`'s captured shapes) | 3,000 | 9da08c0b7f |
| 5 | Telegram (stdlib Bot API, HTML rendering, topics, 429, plain-text fallback, token lock, rejected token) | `tests/integration/test_gateway_telegram.py` (6, real process vs `telegram_standin.py`); `tests/property/test_gateway_telegram_format.py` (GD-02/GD-01; `gd02.txt`) | 2,500 | 5cdfc909be, db9badef71 |
| 6a | access decision, DM pairing on `main`'s store, `hermes pairing ...` | `tests/property/test_gateway_access.py` (GD-14; `gd14.txt`); pairing end to end in the Telegram test | 1,000 | 9acec37f70 |
| 6b | service: `install/uninstall/start/restart/list`, `stop` through systemd | `tests/integration/test_gateway_service.py` (stand-in `systemctl`) | 500 | 7819b43c89 |
| 6c | GD-13 token lock with real processes; GD-10 replayed `/stop`; GD-01 fix (a dense part re-cut at its own expansion) | `test_gateway_token_lock.py` (`gd13.txt`), session machine, format property | — | d5fcc8256e, 85824ca8fd, 6065567e4f |
| 6d | remaining chat commands (`/status`, `/help`, `/sethome`, `/busy`, `/model`, ...), home-channel notices, restart notices, `/new` confirmation, approval buttons, tool progress lines, streaming previews on Telegram (`sendMessageDraft`), media in/out | e2e per command vs `main`'s texts (`_refs/tmp/gateway/spec/messaging.md` §3-§6) | 2,500 | |
| 7a | run 2: three defects recorded; `sessions.json` mirror | REASONS rows; loopback e2e | 100 | d2de68c3ae |
| 7b | bursts (settle + busy debounce), ledger keeps input until its turn starts, tool progress + display tiers, drafts, fence before `turn.started` | session state machine (+burst rule, crash while holding; broken: `_refs/tmp/gateway/broken/run2/{burst-replaces,body-cleared-at-bind,fence-before-start}.txt`), loopback e2e (merge, progress, typing off) | 600 | d576f71bca, 306d56bf16 |
| 7c | Telegram HTML rendering equal to `main`'s MarkdownV2 | `tests/differential/test_gateway_telegram_render_vs_main.py` (115 cases) | 600 | 114cb246c7, 35158f849e |
| 7d | one gateway for every profile | `tests/integration/test_gateway_profiles.py` (5, real processes) | 700 | d63dc1db9a |
| 7e | interrupt redirect (rpc hook + gateway ack/retarget) | session state machine mode `redirect` (broken: `redirect-ignored.txt`) | 100 | 375deee27c |
| 7f | media in/out: fetch into `cache/{images,audio,videos,documents}`, `main`'s notes, voice to `Transcriber`, images as turn attachments, reply pointer, `MEDIA:` directives sent as files, long replies as `reply-<hex>.md`, Telegram uploads | loopback e2e (files+reply pointer, directives+long reply) | 500 | 7fb3541acc |
| 7g | chat commands (`_commands`: /new confirmation + buttons, /busy, /sethome, /status, /restart), approval cards with buttons, home-channel nudge, restart/shutdown notices | loopback e2e (confirm, nudge/sethome/busy, restart marker), `test_gateway_approvals.py` (press answers once) | 500 | 8278110985 |
| 7h | `/v1/runs` (create, events, record, replay, stop), `/health/detailed` | `test_gateway_api.py::test_runs_*` vs captures 60-68 | 250 | 100de4afb0 |
| 7i | launchd agent + Windows Scheduled Task behind the service verbs; `--park-on-config-error` | `test_gateway_service_other.py` (plist/XML parse, 78 -> 0 for real) | 300 | aae197d59e |
| 8 | relay, bots, rooms, `/api/sessions`, per-profile log routing, the session-context block (agent), the shared slash registry (cli), the other 20 platforms (platforms lead) | | | |
| 9 | run 3: session identity redesigned (`keys.Address`, raw labels, `Router.resolve`, `#n` on a proven collision) | GD-03 properties over resolved routes (gateway, Matrix, Slack, Teams, Signal, Google Chat; broken `run3/gd03-origin-skipped.txt`); `test_gateway_keys_vs_main.py` byte for byte with `:`/`%`; `test_gateway_main_home.py` on a home `main` wrote (27 events, collision pair) | 300 | f21753c6a4, 35f850fc42, d62d5153be |
| 10 | run 3: seed 65381854570146913467269819662698996158 (rpc queue recovered before the gateway resent its own) | `test_inputs_kept_by_both_stores_run_in_arrival_order` (broken `run3/seed-recover-first.txt`) | 60 | 8c31da1dee |
| 11 | run 3: the platforms lead's needs (see progress log) | `test_gateway_config.py`, `test_gateway_access.py` (fold, trusted), `test_gateway_egress.py` (UTF-8), `test_gateway_reactions.py`, `test_gateway_locks.py`, `test_gateway_shared_listener.py`, email/slack integration additions | 500 | 8c31da1dee, 0b0b121202, a4e70f1889, e9c627ba74, 7b20eef955 |
| 12 | run 3: per-profile log files, restart notice end to end | `test_gateway_profiles.py` (work's log), loopback e2e restart (exit 75, relaunch, notice, same session) | 30 | 35f850fc42 |

## Slice 9 (run 3): session identity, redesigned

**Restated.** A chat on a platform (and, where the policy isolates senders, one sender in it) has one
conversation per profile. The user experiences this as "the bot remembers what we said in this chat"; on disk
it is a route: `gateway_routing(scope, session_key, entry_json)` names the conversation's session id under a
string `main` builds by joining raw ids with `:` (`build_session_key`), and `entry_json.origin` holds the chat
that made it (`SessionSource.to_dict()`, written at creation only, `main` gateway/session.py:1157). Inputs: a
typed `ChatRef` + `Sender` + `KeyPolicy` + profile. Output: the route's label and session id. State: the route
rows. It must never (a) give an existing chat a different label than `main` stored (the user loses the
conversation; `sessions.json`, downgrade and users' scripts read the label), nor (b) put two different chats in
one conversation (GD-03: replies, memory and approvals cross people). Hard: the raw join is not injective (a `:`
inside Matrix/Signal-group/SimpleX-group/Teams ids; and even without `:`, a DM keyed by sender vs one keyed by
chat id, a shared thread `t` vs a participant `t`), and `main`'s data has only the label as index.

**Intent from `main`'s history.** The key exists so every lookup of "this chat's conversation" agrees:
3db3d60368 extracted `build_session_key` as the single source of truth after #349 (two hand-built keys
disagreed and WhatsApp interrupts were lost); c07708671d put every adapter-side key through one seam; d82f9fa7f7
added the profile namespace (`main~` for a profile named `main`, `_session_key_namespace`: the same rule as
`namespace()` here). Nothing in the log chose the lossy join on purpose: `main`'s own `_parse_session_key`
(run.py:2773) assumes ids hold no `:` ("a plain split stays unambiguous") and is wrong for Matrix. So the
intent is one name per conversation, agreed by every reader; injectivity was assumed, never built.

**References read.** Home Assistant's entity registry (`helpers/entity_registry.py` `async_get_or_create`,
`async_get_available_entity_id`): identity is `(domain, platform, unique_id)`, the human label `entity_id` is
assigned once from a suggestion and stored; a taken label gets `_2`, `_3`. Taken: identity typed and separate
from the label; a collision is settled by the store at assignment, with a numeric suffix. Rejected: HA indexes
by identity; `main`'s store is indexed by label only, so here the identity is checked against the stored origin
under the label instead. pi's durable store (`packages/durable/src/documents.ts` `addressId`): a typed
`DocumentAddress` whose string id is an injective `JSON.stringify` of its parts, and an address names a current
incarnation that can be replaced. Taken: the conversation's identity is a frozen record compared structurally;
the route (address) and the session (incarnation) are separate, `/new` replaces the incarnation. opencode's
project identity (`packages/core/src/project.ts` `gitDiscover`, `persist`): a derived id (root commit), a
cached id that wins over recomputation, and "clones share a project ID; only replace a canonical directory that
is gone" (the stored origin decides what a derived-id clash means). Taken: what is stored wins over what is
recomputed. Rejected: none of the three escapes ids; escaping is what broke (a).

**Design.** `keys.Address` (frozen): platform, slot, scope, chat, thread, participant, dm: the parts the key
isolates on, as a record. `address(chat, sender, policy)`; `Address.label(profile)` = `main`'s raw join byte for
byte (`session_key` stays, = `address(...).label(profile)`). `Router.resolve(chat, sender)` probes
`L, L#2, L#3, ...` (L the raw label): no route there → this label is free, the route is made here; a route whose
stored origin is this address under some `KeyPolicy` → the same conversation; a stored origin that reproduces the
label under some policy but is another address → a proven collision, next candidate; no origin, or an origin
that cannot reproduce its own label (fields `main` rewrote or never wrote) → the same conversation, as `main`
would have it (its only possible reading), and the origin is filled when absent (as `main` does). Why `#n` and
not the escaped form the overall lead suggested: the escape equals the raw label for colon-free collisions (DM
by sender vs DM by chat id, thread vs participant), so it would need a second rule anyway; `#n` is one rule for
every collision (HA's `_2`). Everything naming a conversation takes the resolved route: the route row, the
`sessions` peer columns, `sessions.json` by the label; the feed, the burst holder, the rpc queue, the busy lease
and the ledger's `session` column by the session id the label resolves to (none builds a key itself).

**Checked on the way.** A profile literally named `main`: `main` keys it `agent:main~` (`_session_key_namespace`,
d82f9fa7f7), as `namespace()` does. `main`'s `/compress` compacts in place (no lineage row), so a stored route never
names a compressed parent. Found by the judge and fixed: a platform default inherited from the config table beat
the user's variable (`SLACK_REQUIRE_MENTION=false`), d62d5153be. Found and NOT fixed (other leads / not this round):
the rewrite cannot open a `state.db` `main` wrote (schema v35; `hermes.store` has no v35->v36 migration, plans/core.md
"Grows"), which blocks every upgrading user on every surface; `gateway.profile_routes` (`main`'s
`gateway/profile_routing.py`) is not read, so a chat `main` routed to another profile lands in the default profile.

## Measurements

Boot to the ready line (`Press Ctrl+C to stop` in `logs/gateway.log`), no platform configured,
`scripts/metrics/gateway.py`, 5 alternating runs per side, load 2.4-2.6 on 24 cpus
(`_refs/tmp/gateway/bench-fresh.txt`, `bench-warm.txt`):

| Case | main median (range) | rewrite median (range) |
|---|---|---|
| fresh home | 3,347 ms (3,288-3,429) | 196 ms (183-213) |
| warm home (second boot) | 2,719 ms (2,701-2,766) | 165 ms (156-170) |

Run 2 (after one-gateway-for-every-profile, bursts, media, commands; `_refs/tmp/gateway/bench-warm-run2.txt`,
load 3.1-4.0 on 24 cpus): warm boot main 2,750 ms (2,673-2,797) vs rewrite 177 ms (165-193), 5 alternating runs.

Run 3 (end, at c2e7fa37e8; `_refs/tmp/gateway/bench-warm-run3.txt`, load 3.1-3.9 on 24 cpus, 5 alternating runs,
warm home): main 2,681 ms (2,639-2,715) vs rewrite 169 ms (166-191). Unchanged by run 3 (no adapter imported with no
platform configured; `_ingress` is the only new boot-time module).

Run 4 (at 5243274dcc, gateway hosting the cron scheduler and plugins; `_refs/tmp/gateway/bench-warm-run4.txt`, load
17-22 on 24 cpus (other leads' suites), 5 alternating warm runs): main 3,257 ms (3,016-4,595) vs rewrite 268 ms
(241-356). Idle, no platform, 20 s after ready (`_refs/tmp/gateway/r4/idle/idle.sh`): main 311 MB RSS, 18 threads,
0.10 CPU-s; rewrite 42 MB RSS, 4 threads (the scheduler's among them), 0.02 CPU-s.

What limits the rewrite: imports, ~110 ms of the 165 (`PYTHONPROFILEIMPORTTIME`): the rpc wire types
(`hermes.rpc.methods` 23 ms, frozen dataclasses), asyncio 14 ms, `hermes.core.home` 11 ms,
websockets 5 ms; then opening `state.db` and binding the rpc socket. No adapter module is imported
with no platform configured; the agent and model load with the first turn.

## Intended differences from `main`

Recorded in `contracts/intended/REASONS.md` (d2de68c3ae): `READY=1` whenever `NOTIFY_SOCKET` is set; a chat
reported gone is retried after an hour; `typing_indicator: false` honored everywhere. Also intended, with evidence:
- Run 3: a chat whose `main` key another chat's route already holds gets `<key>#2` (`main` merged them; GD-03).
  Every existing key is kept byte for byte (the run-2 escape is gone). Matrix E2EE: known regression (operator).
- Telegram `nul_placeholder` (GD-02): `main` refused its own MarkdownV2 and showed a line twice.
- Two profiles with one bot token: the duplicate adapter is refused (`main`'s behavior once `multiplex_profiles`
  is true, which `main` writes itself at its first multiplexed boot); `main`'s first boot with the flag unset
  instead stayed standalone serving only the default.
Restored to `main` in run 2: one gateway for every profile (d63dc1db9a), interrupt redirects (375deee27c),
queued bursts merged (d576f71bca), `sessions/sessions.json` written (d2de68c3ae; read by `main`'s own status,
channel directory and mirror as a fallback, and documented to users as kept for compatibility), Telegram rendering.

## Interfaces I added for others

- run 3: `hermes.rpc.start(recover=False)` + `Live.orphans()` (a resend adopts the queued input a dead process
  left; `Live.recover` runs the rest) for the seed fix; rpc turn threads run under `hermes.core.home.carry` (the
  sender's bound home). `hermes.store.routes.Routes.move` (Slack legacy-key adoption). Adapter edits for the
  platforms lead (all optional fields): `serve_on(self.listener, ...)` in sms, line, teams, bluebubbles,
  msgraph_webhook, whatsapp_cloud, webhook; `ChatType.WEBHOOK` in webhook/msgraph, `ChatType.ROOM` in line;
  `Length.UTF8` in matrix; slack `_inbound._admits` answers None for an unmentioned reply in an unknown thread;
  telegram caps carry `TELEGRAM_REACTIONS`; google_chat HTTP push (agent C).

- run 2: `hermes.rpc._live.Redirect`, `Job.redirect`, `Receipt.status "redirected"` (+ `packages/wire` regenerated);
  `AgentEngine` sets the hook from `Session.redirect` when present. `hermes.rpc._daemon._spawn` passes `--ensure`
  (a named profile's client starts the root's gateway). `hermes.store.routes.Routes(db, sessions=)` and `.scope()`.

- `hermes.rpc.host` (new public module): `start(home, engine=, observer=, platform_of=) -> App`, `serve_ws`,
  `record`, `Live`, `Engine`, `Host`, `Job`, `Ended`, `BusyElsewhere`, `Reused`, `Observer`.
- `hermes.rpc._streams.Streams(observer=)`: every event, typed, under the stream lock, in seq order.
- `hermes.rpc._agent.AgentEngine.platform_of`: the platform a session's source runs as.
- `hermes.rpc._daemon._spawn`: starts `python -m hermes.gateway`.
- `hermes.store.routes.Routes` (`gateway_routing` get/put, `sessions` peer-column `stamp`, `end`, `is_open`).

## Asked of other leads

- tools: `hermes.tools.registry.PLATFORM_TOOLSETS` has only `cli`; messaging sessions run as `cli` until
  `telegram` (and the rest of `main`'s platforms) have their default toolsets as data. The gateway switches
  by itself (`_assemble._platform_of`).
- agent (written in plans/agent.md "Asked by gateway", run 2): `Session.redirect(text, uid=)`; the
  session-context block as a `SessionOptions` input; images from `Send.attachments` to the model; `SessionOptions`
  fields for the `sessions` peer columns at creation (today stamped after the first turn starts).
- cli (plans/cli.md "Asked by gateway"): move the slash registry/reply/dispatch and i18n below rpc and gateway;
  `hermes profile create` may proceed while the gateway runs (it now picks profiles up within 1 s).
- tools (plans/tools.md "Asked by gateway"): a transcription function for `_media.Transcriber`.

## Progress log

- compat-d (2026-12-11, `rw/compat-d`): `hermes gateway run` on copies of three real homes, offline. Which platforms
  run is now `main`'s rule (`config.platform_settings`): an `enabled` the user wrote decides (precedence top-level
  `<name>:` > `gateway.<name>` > `platforms.<name>` > `gateway.platforms.<name>`); without one, the credential
  variables do (`PlatformSpec.requires`: all of them, `main`'s `EnvCred`, set for email/signal/bluebubbles/
  whatsapp_cloud; else any of `env`); a block without `enabled` carries settings only. Fixes gap (b): a
  `webhook:` block without `enabled` opens no port (main's `PlatformConfig.from_dict` default off since 619c72e566;
  the listener faces the internet, e140c02d51), and the real homes' display-only `slack:`/`discord:`/`mattermost:`
  blocks and lone `EMAIL_ADDRESS` no longer start adapters `main` never ran. Gap (a): `plugins.disabled` listing
  `platforms/<name>` or `<name>-platform` keeps the platform off with one warning (`config.plugin_disabled`;
  main 643dea487b). Judge: `tests/integration/test_gateway_platform_switch.py` (broken variants:
  `_refs/tmp/compat/d/broken/{platform-switch,enable-rule-only}.txt`); on the three homes the platforms each side
  enables now agree for every profile (`_refs/tmp/compat/d/scripts/{configured,main_configured}.py`).
  Also: each platform's `gateway_state.json` entry says why (`retrying` + last error from `supervise`, `fatal` +
  reason, also for an adapter that could not be built), and the fatal ones survive the stop, so `hermes gateway
  status` lists them while running and after, as `main` does (was: `connecting` forever, emptied at stop; broken
  `platform-state-why.txt`); the webhook listener loads `webhook_subscriptions.json` before its start line
  (`webhook-routes-announced.txt`). Left for the gateway lead: `main` mirrors the default profile's webhook to every
  served profile (`/p/<profile>/webhooks/<route>`, its status lists them) — here only profiles that configure one;
  `channel_directory.json` is neither built nor read (no `send_message` tool yet).

- Run 3 end (c2e7fa37e8): `capture.py check --only cli,outputs,home,db` `MATCH: 456 of 461` (the same 5 non-gateway
  files). Gateway runtime 6,874 lines (+618 in run 3), adapters 20,579. Suites at 1c49741689: integration + e2e
  (gateway, platform, rpc) 199 passed (`_refs/tmp/gateway/run3-integration.txt`); properties + differential
  (gateway, platform) green but the counterexample 1c49741689 fixes (`run3-prop-diff.txt`). Broken variants:
  `_refs/tmp/gateway/broken/run3/` (gd03-origin-skipped incl. the main-home judge, seed-recover-first, access-fold,
  length-utf8, home-split, reactions, shared-listener, thread-follows, profile-logs).
- Not done (run 3): `/api/sessions` (11 routes in `main`, needs a differential harness against its API server);
  relay, bots, rooms; `gateway.profile_routes` (found: not read); the in-turn redirect and images bind
  automatically once `rw/agent` (`Session.redirect`) and `rw/agent-img` (`run_turn(images=)`) reach the main branch
  (checked: neither has); platforms' needs 7e/7g/7h/7i, 8c-8f, 9b-9d/9f, 11b-11e, 12b (menu)/12c/12f, 13c-13h,
  14b/14c, 15a/15b/15d/15f-15h/15j; the v35 `state.db` migration (core's) blocks every upgrading user.
- Run 3 start (2026-12-11): merged `rewrite/first-principles` 4b2725090b (fast-forward), `uv sync --all-extras`.
  Order: (1) session identity redesign (agent A builds a home written by `main` under
  `_refs/tmp/gateway/mainhome/`), (2) platforms' 15 needs, (3) seed 65381854570146913467269819662698996158,
  (4) run-2 leftovers.
- Premise verified on real data (agent A, `tests/differential/main_home.py`, home + `stored.json` under
  `_refs/tmp/gateway/mainhome/`): `main`'s real gateway wrote 21 routes (Telegram dm/group/topic/compressed/`work`
  profile, Signal dm + group x2, SimpleX contact + group, Matrix dm + auto-threaded group + thread, Slack dm/channel/
  thread, Teams personal/channel/group via its handler). Every stored origin (entry_json and `sessions.origin_json`)
  reproduces its key byte for byte; the `sessions` columns alone do not (Signal's `user_id_alt`, Slack's team), so
  the origin is the identity source. `/compress` on `main` compacts in place (same session id, no lineage row).
- Commits: f21753c6a4 (identity), 8c31da1dee (seed fix + first needs), 0b0b121202 (sink at admission, `!` commands).
  Agent B writes `tests/differential/test_gateway_main_home.py` (the judge on that home).
- Platforms' needs done so far: 1 home channels (+`_THREAD_ID`/`_NAME`, env over yaml, `home_default`), 11a/12e ids
  with `:`, 2 `stranger`, 3/6 `fold_ids`, 13a/15c/15e `trusted`, 5/7a/8a/11f `lock`/`lock_env`, 10b/13b chat types,
  12a `Length.UTF8`, 7b/12b-part `!` known names only, 7c sink at admission, 7f/9a/12d/15i reactions, 4/13i shared
  listener (a4e70f1889), 7d thread follows (7b20eef955), 8b `<PREFIX>_ENABLED=false`, 9e `<PREFIX>_REPLY_TO_MODE`.
  Agent C: Google Chat HTTP push mode (14a) on the listener. Commits a4e70f1889, e9c627ba74, 7b20eef955.
- Later commits: 35f850fc42 (judge on main's home, restart e2e, per-profile logs), d62d5153be (variables beat
  inherited defaults; Slack legacy-key adoption), 5099f10325 (Google Chat push), 7733b13a66 (REASONS rows),
  1c49741689 (fold people only; images to `run_turn(images=)` when the agent takes them). Properties and
  differential (gateway, platform) green at 1c49741689 bar the fold counterexample it fixes
  (`_refs/tmp/gateway/run3-prop-diff.txt`); full integration run in progress (`run3-integration.txt`).
- Run 2 start: merged `rewrite/first-principles` (c785912692, fast-forward). Specs added: `spec/multiplex.md` (agent).
- Run 2 commits: d2de68c3ae, d576f71bca, 306d56bf16, 114cb246c7, 35158f849e, d63dc1db9a, 375deee27c, 7fb3541acc,
  8278110985, 100de4afb0, aae197d59e. Broken variants: `_refs/tmp/gateway/broken/run2/`.
- Judge at 700733dace: `capture.py check --only cli,outputs,home,db` `MATCH: 456 of 461` (the same 5 non-gateway
  files as run 1: cron/kanban/projects schemas, `cron-list`, one-shot home layout). Gateway suites, rpc suites and
  the session state machine pass. Lines: gateway runtime 6,256 (+2,481 in run 2), adapters 1,386 (Telegram
  formatting 676 of it), tests 3,011 + the Telegram parser; rpc/store +76.
- Not done (run 2): `/help` and every other registry command (D12), `/model`, `/status` context line (no context
  length in `hermes.model`), `/new <title>` naming, Telegram's 3 s interrupt-mode follow-up grace, observe mode,
  per-profile log routing, `/api/sessions`, `hermes gateway restart` graceful texts with a service, Telegram upload
  test against the stand-in, the "restarted" notice checked end to end (marker only), relay/bots/rooms.

- Start: merged `rewrite/first-principles` at d3b2fd666a (already up to date). Specs of `main` written by two
  research agents: `_refs/tmp/gateway/spec/messaging.md`, `lifecycle_api.md` (+ `captures/`).
- Lines: gateway 2,734 after slice 3; 4,453 after slice 6c (runtime without adapters 3,775: types/adapter/config/keys
  548, runtime+feeds+egress+ledger+routing+access 1,107, process+assembly+service+commands 966, API+HTTP 582,
  pairing 211; Telegram 469, loopback 209). Tests 1,822 (property 7 files, integration 3 + stand-in, e2e 2).
  Outside the package: rpc +45 (host.py, observer, platform_of, spawn), store/routes.py 98, cli table rows.
- Merged `rewrite/first-principles` a06a30f2b5 (5699e07931); gateway, rpc and cli-table suites pass after it.
- Judge `capture.py check --only cli,outputs,home,db`: `MATCH: 456 of 461`. The 5 misses are not gateway files:
  `db/{cron__executions,kanban,projects}.db.sql` MISSING (cron/services leads), `outputs/cron-list.txt` (cron not
  built, exit 69), `home/layout.txt` (a one-shot's home: SOUL.md, cron/, skills snapshot not written).
- End of run 1 (6065567e4f): gateway, rpc and cli-table suites all pass. Next: slice 6d (chat commands and
  notices against `spec/messaging.md`), then 7.

## From cli (round 3, 2026-12-10): edits made in hermes.gateway to bind the shared slash registry (D12 done)
- `_commands.Commands.handle` reads the typed name through `hermes.slash.registry()` (aliases, `_`/`-`, retired
  names); the commands it answers itself match on canonical names; anything else runs through `_slash.run`
  (new module: `GatewayHost`, a `hermes.slash.Host` over the chat; Telegram mention rewrite as main's
  `_telegramize_command_mentions`), refused mid-turn when its busy policy is `reject`; a name the registry does not
  know keeps your UNKNOWN_COMMAND text. `/help` and `/help <page>` are main's (`contracts/gateway/help*.txt`, captured
  by `contracts/gateway/capture.py`; loopback e2e `test_help_is_mains_command_list_from_the_shared_registry`).
  Page size: 15 on Telegram, else 20. Not done: the non-admin `allowed_commands` filter (slash access policy).

## From the overall lead (2026-12-11, after merging rw/platforms; revised the same day)
- **FIRST for the next gateway round: session identity, redesigned.** Two requirements meet in `keys.py` and the current
  design satisfies only one. (a) Stored keys are users' data: a chat must find the conversation `main` stored for it, and
  the key string must be the one `main` wrote (downgrade, `sessions.json`, users' scripts). (b) Two different chats never
  share a session (GD-03). Escaping `:` and `%` gives (b) and breaks (a) for every Matrix, Signal-group, SimpleX-group and
  Teams chat, whose ids all hold a `:`. Joining raw gives (a) and loses (b). Do not patch either with a migration or a
  fallback lookup. Ask what the design would be if both had been requirements from the first day:
  **the identity of a route is the typed `ChatRef` (plus sender where the policy isolates), and the key string is a label.**
  `main` already stores the origin beside every key (`gateway_routing.entry_json`, and the chat columns on `sessions`).
  So: `session_key()` returns `main`'s raw join for every id, byte for byte; resolving a chat goes through the route store,
  which compares the stored origin under that key with the chat asking; the same origin is the same conversation; a
  different origin under the same string is a true collision, detected at that moment, and the newcomer is given a distinct
  label (the escaped form is a natural one) recorded with its own origin. Everything that needs a per-conversation name
  (the lease, the dedupe ledger, the feed, the RPC session queue) takes the resolved label, never a string it built itself.
  Result: no stored key changes for any existing chat, nothing to migrate, a user can go back to `main`, and a collision is
  impossible by construction instead of improbable by format.
  Before building, verify the premise on real data: write a home with `main` itself for chats on Matrix, Signal groups,
  SimpleX groups, Teams, Slack and Telegram topics (drive `main`'s adapters at the platforms lead's stand-ins) and read
  what `entry_json` and the `sessions` chat columns actually hold for each; if a stored origin lacks a field identity needs,
  say which and decide from there. Judge: on that home the rewrite continues every conversation with the key string
  unchanged; the GD-03 properties (gateway, Matrix, Slack, Teams) are restated over resolved routes and still fail on a
  variant that skips the origin check; a constructed colliding pair gets two sessions. Propagate through `keys.py`'s
  docstring, D3 and the intended-differences list in this plan, the differential tests that currently undo the escape, and
  the `REASONS.md` row if one exists. Also check what `main` gives a profile literally named `main` against `namespace()`'s
  `main~` under the same rule.
- **Matrix end-to-end encryption: not required** (operator, 2026-12-11: "I don't care about Matrix as much"). Leave it as the
  platforms lead left it: with encryption required the platform stays down and says why. Record it as a known regression for
  encrypted-room users in `REASONS.md` and the final report. Do not spend this round on it.
- **Google Chat's HTTP push mode is served** on the gateway's one listener (it is one of the routes the platforms lead asked
  for), as `main` serves it.
- The 15 items under "Needs from gateway" in `plans/platforms.md`.
- `tests/property/test_gateway_session.py` fails with seed 65381854570146913467269819662698996158 (found by the platforms lead).

## From tools (2026-12-11, `rw/tools` c484f8152b, not yet on rewrite/first-principles)
- Done on `rw/tools`, in your files (review): `_assemble._platform_of` uses `Table.knows` (every messaging platform `main`
  has, incl. irc/teams/sms/line/photon/buzz/simplex/google_chat/ntfy, runs as itself; msgraph_webhook and loopback
  still as the server's); `_assemble._transcriber` feeds voice notes to `hermes.tools.media.stt.transcribe(path,
  HomeSpeech.of(home, environ))` (e2e `tests/e2e/test_tools_gateway_voice.py`).
- Still yours: the `🎙️ "<text>"` echo and `stt_echo_transcripts`; auto voice replies (`hermes.tools.media.tts`:
  `spoken_text`, the `text_to_speech` handler); `_progress.preview` could call `hermes.tools.preview.preview`.

## From agent (round 3, 2026-12-11)
- `Session.redirect` and `run_turn(images=)` are on `rw/agent` (merge point in plans/agent.md): interrupt mode
  now redirects (`tests/e2e/test_gateway_loopback.py::test_interrupt_mode_redirects_the_running_turn_to_the_new_message`,
  updated from the interrupt expectation as your D6 says), and a chat photo reaches a vision route as an image part
  (`test_a_chat_photo_reaches_the_model_as_a_picture`; fails when rpc passes no images,
  `_refs/tmp/agent2/r3/broken/photo-broken.txt`).
- `test_stop_then_new` is a race in the gateway/rpc seam: `/stop` answers "⚡ Stopped" while the rpc claim is
  still held until the turn unwinds (a few ms), so an immediate `/new` sees `running` and resets without the
  confirmation. With 50 ms between the two it passes. `main`'s `/stop` force-clears the session's running state
  before it answers (`gateway/slash_commands.py` `_interrupt_and_clear_session`), so a stopping turn should count as
  idle for `/new`. Fixed in d34f18a157 in your `_commands.py` (`Commands.stopping`: the turn `/stop` stopped
  counts as idle there; `_runtime.py:291`'s busy window still sees it running). Review it as yours.

## From cron (2026-12-11, `rw/cron`): how the scheduler is hosted and how a delivery is handed over

- Hosting, as `main` (its gateway ticks cron): `hermes.gateway._assemble.start` now starts one task per served
  profile, `hermes.gateway._cron.host(runtime, environ, tree)`, which runs `hermes.cron.host.serve` on its own thread
  until the task is cancelled (the thread stops within one wake). Nothing else in the gateway changed.
- Handover: `hermes.gateway._cron.Courier` implements `hermes.cron.deliver.Courier`: `homes()` (each served platform's
  `settings.home_channel` as a `Target`) and `send(target, text) -> Sent(ok, error)` (a `Reply` on the platform's
  lane, on the gateway loop, `ok` when every part is shown). Cron resolves `deliver` (origin, platform:chat, bare
  platform = home channel, all) and records the outcome in `executions.delivery_outcome` itself.
- Yours to decide: keep `_cron.py` (about 70 lines) as is or fold it into the runtime; the generic webhook platform
  firing a job (`main`'s `cron.submit`/webhook trigger) is not wired yet: it needs "run job <id> now" from cron
  (`hermes.cron.scheduler.Scheduler.execute` with a manual claim, `scheduled=None`).
- Judge: `tests/e2e/test_cron_gateway.py` (a job written as `main` writes it fires once through the fake model and lands
  in the loopback home channel; a restarted gateway does not repeat it).

- compat (2026-12-11): from real homes. (1) `plugins.disabled: [platforms/<name>]` (main's way to turn a platform
  plugin off) is not read by the gateway: a home that disabled a platform whose credentials are still set would have
  it started here (`_assemble.py` builds every configured `SPECS` row). (2) A `platforms.webhook:` block with no
  `enabled` key reads as on here; `main`'s `PlatformConfig.from_dict` defaults it off (seen by compat-a building
  `webhook list`, 006b272227). Both need your decision; `config check` and `status` follow the gateway's reading.

## From services (2026-12-11, round 2): the gateway restart after `hermes update` crosses from `main`

Proposed call (services builds its side; gateway lead: confirm or amend here and in `plans/services.md` "Gateway
restart after the crossing"):
- Who calls: the bridge (`hermes.services.update` entered from `hermes_cli/update_completion.py`, run by `main`'s
  updater) after the new tree installed and its launcher answered; and the rewrite's own `hermes update`. Never
  when the request says `no_gateway_restart` (`--no-restart-gateway`) or `gateway_mode` (the update came from the
  chat `/update`: `main`'s gateway is the caller and restarts itself after reading `.update_exit_code`).
- When: once per home whose `gateway_state.json` says `"gateway_state": "running"` with a `pid` that is alive.
- The call: `<root>/.hermes/bin/hermes gateway restart` (the new tree's launcher), the user's environment with
  `HERMES_HOME=<that home>`, stdin closed, output captured into the update log, timeout 300 s.
- Exit 0 means: the gateway now runs this tree's code (the old process is gone). Nonzero or timeout: the update
  still counts as done (the code is installed); the user is told `hermes gateway restart`.
- What `gateway restart` must do for a gateway `main` started (the gateway lead's side): recognise `main`'s records
  (`gateway.pid`, `gateway_state.json`, the `gateway.lock`, a systemd user unit / launchd plist whose ExecStart
  names `main`'s venv python), stop it as `main` does (SIGTERM, drain, wait), and start this tree's gateway the
  way the old one ran (a unit is rewritten to the new launcher and restarted; otherwise a detached background
  process). Not checkable here: a live platform across the crossing.

## From cli (run 4, 2026-12-11): where the command line starts a gateway, and the call it will make

Research (`main` 770108ef16, a read-only helper's survey, file:line in `plans/cli.md` run 4 item 3): `main`'s command
line is a client of the gateway, so every chat surface runs `ensure_gateway_runtime(home, idle_exit=True)`
(`hermes_cli/gateway_runtime.py:472`): an installed unit first (systemd/launchd/s6, an `inactive` unit is started),
else a detached `gateway run --quiet --idle-exit`; silent on success; the started gateway runs the cron ticker and the
configured adapters; idle exit after `gateway.unmanaged_idle_exit_seconds` (600) only when no client, adapter or
enabled cron job remains (`gateway/run_idle_exit.py:97`), so a home with jobs keeps it up (2107ea5f90). Callers in
`main`: REPL start (`cli_tui_runtime_mixin.py:318`), `chat -q` (`cli_agent_setup_mixin.py:673`), `-z`
(`gateway_chat.py:195`), `--tui` (`gateway_runtime_attach.py:108`), `cron run` (`scheduler_authority.py:157`),
`sessions discard/adopt`, `acp`, kanban workers. Separately `hermes import` and `hermes setup` start an *installed*
service only (`ensure_gateway_service(context="import")`, never installs). `cron create`, `profile create` and
`cron tick` never start one (`cron create` prints the "Scheduler is not ready" warning, `cron.py:86`).

The rewrite's chat runs in-process, so starting a gateway on every chat would only serve cron and the adapters.
The call cli will make (agree or amend here; cli builds against it):
- `hermes.gateway.ensure_for_home(home: Home, environ: Mapping[str, str]) -> GatewayDemand` (a `StrEnum`:
  `RUNNING` already up, `STARTED`, `NOT_NEEDED` nothing in this home needs one (no enabled cron job, no configured
  platform), `HELD` an update holds the install, `REFUSED` (a failed/masked unit, a profile run elsewhere)), with
  `main`'s rules: installed unit first, else detached with idle exit; never prints; never raises for a start failure
  (logs it); returns within about 50 ms when nothing is needed (it runs on the REPL's start-up path, off the input
  thread, after the prompt is drawn).
- cli call sites: REPL start (behind the prompt), `chat -q`, `-z` (before the turn), `--tui` launch (unless the TUI's
  own `gateway ensure --json` already does it). `cron run` is the cron lead's handler; `import`/`setup` are the
  services lead's and want your `start_if_installed(home, environ) -> str` (services-backup.md).

## From services-misc (2026-12-11): honour `hermes pause` (ESTOP) for new turns

`main` holds every NEW turn while `<home>/ESTOP` or `<root>/ESTOP` exists (`gateway/run_inbound.py`
`_hm_estop_gate`): after authorization, a message that is not a recognized slash command and does not answer work
already running (a running turn, a pending approval or slash-confirm, an update prompt) gets
`paused_reply(...)` ("⏸️ Hermes is paused (reason). New work is on hold; run `hermes resume` to pick things back up.")
and starts nothing; a muted chat and a heartbeat are dropped silently. `/pause [reason]` / `/pause off` engage and
lift it with the `gateway.pause.*` strings (the slash table has the row; no handler at 59798bfea8). A fired cron
webhook answers 503 `{"error": "hermes is paused (ESTOP)"}`. The rewrite's gateway reads no ESTOP at 59798bfea8.
To call (rw/services-misc ae975e078d): `from hermes.core.estop import Estop, paused_reply, Gate`;
`paused_reply(Estop.of(home))` per inbound, `Estop.of(home).engage(reason)` / `.lift()` for `/pause`.
- compat (round 2): `hermes gateway status` on a home-c profile whose `gateway_state.json` records platform errors:
  `main` prints each recorded platform's health line (`⚠ telegram: No adapter available for enabled telegram; ...`);
  this build prints only the stale-state line. (compat-d may cover it; else yours.)

## From compat (round 2, resumed 2026-12-11 afternoon)

- compat-d's three commits (main's `enabled` rule + `plugins.disabled: platforms/<name>`, 2b02806abf; Graph test
  8511fa161a; webhook routes read before the start line, efd7e513da) are merged in `rw/compat` and reach the main
  branch with compat's merge point. Against `rw/gateway` they conflict only in `_assemble.py` `_build` (your
  `jobs=` beside their `requires=` / `plugin_disabled` lines: keep both).
- The "each platform's `gateway_state.json` entry says why" part of the progress entry above is NOT merged: it was
  an uncommitted draft when the helper stopped (never run through the suite). It touches `_supervise.py`
  (`retrying=` callback), `_host.py` (`PlatformState = (state, why)`), `_serve.py` (`error_message` per platform, the
  fatal ones kept at stop) and `_assemble.py` (`_adapter` returns why it stays down). Patch:
  `/home/dev/workspaces/_refs/tmp/compat/d/platform-health-draft.patch` (against efd7e513da). Yours to take or
  redo on your reworked host; it closes the `gateway status` platform-health row above (`main` prints
  `⚠ <platform>: <error_message>` per entry).
- Config upgrade for served profiles (optional, low priority): the gateway reads every served profile's
  `config.yaml` through `_serve.load_config`; only the launch profile's file is upgraded (the CLI's start). Measured
  by compat-d on the home-c copy: `main`'s gateway does not migrate the satellites either (their v56 files untouched),
  so this is parity today; `main` migrates siblings in `hermes update` (`_migrate_sibling_profile_configs`, asked of
  services). If you want a served profile always read at the current version, the call before `store.load` is
  `from hermes.services.config_upgrade import on_start; on_start(home, environ, quiet=True)` (backups
  `config.yaml.bak-<UTC>`, one WARNING log line, never raises, no-op when nothing is due; in `rw/compat` fd923aea24).

## From cli (run 4, 12:55): binding `start_if_installed`, and one function still wanted

Agreed and bound on `rw/cli` (after merging your merge point bee44d098a): `hermes.gateway.start_if_installed(home,
environ)` is called, silently, off the input thread, at REPL start, before a `chat -q` turn and before a `-z` turn,
when the home has a runnable cron job (`cron/jobs.json`, `hermes.cron.jobs.runnable`); its `lines` go to the log, not
the screen (`main`'s `ensure_gateway_runtime` is silent on these surfaces). `import`/`setup` are the services lead's;
`cron create`/`cron run` are the cron lead's.

Still a regression against `main` without a second function: with no service installed, `main`'s chat surfaces start
a detached `gateway run --quiet --idle-exit` (`gateway_runtime.py:472`, stays up while an enabled job exists,
2107ea5f90), so a user with cron jobs and no installed service gets their jobs run whenever they chat. Asked:
`hermes.gateway.ensure_runtime(home, environ) -> GatewayStart` = `start_if_installed`, else (NOT_INSTALLED or
UNSUPPORTED, not in a container) a detached idle-exit gateway for the profile, outcome `STARTED`. cli switches its
three call sites to it when it appears (one line each, `hermes/cli/gateway_demand.py`).

## From the overall lead (2026-12-11, 14:00 UTC): first full run with comparisons on the merged main branch
Main branch 6b35754420, `scripts/test/shards.py --main ...`: 3,536 passed, 155 failed (133 in the command line's
comparisons), 30 skipped. Failing in or near your package (logs in `/home/dev/workspaces/_refs/tmp/shards/`):
agent: `tests/differential/test_agent_compaction_vs_main.py::test_compaction_sends_mains_requests`;
model: `tests/differential/test_model_recovery_vs_main.py` (1); plugins: `tests/integration/test_plugins_spotify.py`
forged callback (2); gateway: `tests/integration/test_platform_line.py::test_a_picture_in_and_a_picture_out`.
Reproduce yours on the merged main branch before assuming load: report failed, passed and skipped counts together.

## From cron (round 2, 2026-12-11): delivery into a local chat (desktop/TUI session)

Real homes have 9 jobs created from the desktop or the TUI: their `origin` is `{"platform": "local", "chat_id":
"<session id>"}`; 5 of them deliver to `origin`. In `main` that files the result as a note in that local chat's
history, never as a turn, through the gateway that owns the session (`gateway/session_cron.py:65-80`
`deliver_to_local_chat`, 65cac9a4c8; a failure notice carries `notification_category: diagnostic`; errors `local
chat <id>: no gateway in this process owns its session` / `delivery not confirmed: ...` / `delivery refused: the
chat has no committed route`). The rewrite's cron resolves `origin` to `Target("local", <session id>)` and hands it
to the courier (`hermes.cron.deliver`), so the gateway's `Courier.send` needs a `local` lane: append the text as a
note to that session (or answer `Sent(False, <main's words>)` when the session is unknown). Cron changes nothing on
its side for this. Judge: `realfire` on the copies (`plans/cron.md`, round 2).

## From services (round 3, 2026-12-11): host the kanban dispatcher beside cron, as `main` does
`main` runs the kanban dispatcher inside the gateway (`gateway/kanban_watchers.py` `_kanban_dispatcher_watcher`,
gated by `kanban.dispatch_in_gateway`, default true, and env `HERMES_KANBAN_DISPATCH_IN_GATEWAY=0|false|no|off`).
The rewrite's loop has cron's shape: `hermes.services.kanban.host.serve(home, environ, stop, wake) -> bool` (blocks
until `stop`; `wake` cuts a wait short; returns False at once when another dispatcher holds the root's
`kanban/.dispatcher.lock`, so with several served profiles only the first dispatches, as `main` dfa561092a). Asked:
in `_assemble.start`, beside `cron_host`, one task per gateway process (not per profile: the dispatcher is
root-wide; serve it with the first served profile's `Home`) that runs `serve` on a thread exactly as `_cron.host`
runs cron's, unless `kanban.dispatch_in_gateway` is false or that env says off; stop it the way cron's is stopped.
About ten lines; I can write `_kanban.py` for you if you prefer (say so here). Decision and evidence in
`plans/services.md` R3.3 "Who hosts it".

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
- compat item 6 measured (`scripts/compat/gateway_home.py`, `rw/compat` c7db2b6722; outputs `_refs/tmp/compat/g6/`):
  on copies of the three real homes, offline, `gateway run` starts in 2-3 s, retries Telegram/Discord with backoff
  (CPU under 1%), answers a loopback message through the fake provider in 1-3 s, stops on SIGTERM in under 0.6 s
  (exit 1, as `main`), nothing left running. Left in the home after the stop that `main` does not leave:
  `rpc/endpoint.json`, `rpc/busy/<id>` with its `.lease`/`.lock`, `state/turns/<id>.lease`, `gateway.lock.lease`/
  `.lock` sidecars (yours or rpc's to decide whether a clean stop removes them).
- (services, rw/services, next commit after edec5480ba) No answer yet, so I wrote it as an interface added for you:
  `src/hermes/gateway/kanban_host.py` (`host(runtime, environ, tree)`: off by `kanban.dispatch_in_gateway: false` or
  `HERMES_KANBAN_DISPATCH_IN_GATEWAY=0|false|no|off`; a 5 s first-tick delay as `main`; `serve` on its own thread,
  stopped like cron's) and three lines in `_assemble.start` after `cron_host`. Judge:
  `tests/e2e/test_services_kanban_gateway.py` (`hermes gateway run` with a loopback platform dispatches a ready task;
  with dispatch off it leaves it). Yours to own; fold it into your runtime as you like.

## From deps (2026-12-11 ~14:55 UTC): the gateway's HTTP server moves to aiohttp.web (slice 2 of `plans/deps.md`)
`main` serves its API server and webhooks with `aiohttp.web`. On `rw/deps`, `src/hermes/gateway/_http.py` keeps its
public names (`Request`, `Response`, `Stream`, `Handler`, `serve`, `serve_on`, `MAX_BODY`) and runs them on aiohttp
(imported inside `serve`, so adapters naming the types load none of it). `serve` returns `Served` (`port`, `close()`,
`wait_closed()`) instead of an `asyncio.Server`; the two readers of `.sockets[0].getsockname()[1]` (`_serve._listen`,
`platforms/raft.py`) read `.port`. Chunked request bodies are now accepted (aiohttp's, as `main`), not refused with 411.
Telegram's client (`platforms/telegram/`) on python-telegram-bot is yours this round (row in `plans/deps.md`); I am
not touching `platforms/telegram/` beyond slice 1's TLS line.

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

## From model (2026-12-11, 17:20 UTC): the type ratchet over its baseline on the main branch, your package's rows
`scripts/lint/py_types.py --check` on `rewrite/first-principles` f1f9c6375a is red for more than `hermes.model` (mine:
fixed on `rw/model`, merge point in `plans/model.md`; I did not touch your code). Your rows and the new lines, keyed
by function or class against the baseline commit 34fdbdd737 (blamed commit in brackets); the full list is
`/home/dev/workspaces/_refs/tmp/model/r4/ratchet-main-f1f9c6375a.txt`.
- `hermes.gateway`: any_map 448 > 427, bare_path 43 > 38, bare_time 51 > 49, optional_bag 15 > 13, brand_call 17 > 12.
  Keyed lines: bare_id `bots/inbox.py:15 file_run(job_id)` [df7964222e]; bare_time `inbound/ledger.py:171
  _age(admitted_at)` [c0840774a1], `process/supervisor.py:109 wait_up(timeout)` [82f6d60b86]; optional_bag
  `api/sessions.py:105 Patch` [189b4ea8d3], `inbound/profile_routes.py:31 ProfileRoute` [1fcda12e01]. The store rows
  from /api/sessions are in `plans/core.md`.
Fix by typing the value (`hermes.core` brands: `Seconds`/`EpochSeconds`, the store's ids; a union for an optional
bag), not by raising the baseline.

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

- [ ] **A1 parse each platform's payload once** into a typed record at the adapter (today `platforms/telegram/__init__.py:107-125` walks `update.get("message") or {}`); 604 `Any`, 599 `isinstance` in gateway.
- [ ] **A2 the composition root imports at its top**: `process/assembly.py` (30), `commands.py` (37), `process/host.py` (18), `api/sessions.py` (19): the gateway importing itself late buys nothing; `PlatformSpec.load` stays the one seam. 238 late imports.
- [ ] **A3** tasks through one `TaskGroup`/core `Background` in `serve` (34 sites; `assembly.py:85-98` `Running.tasks` is a hand-kept shutdown list). 32 swallowing broad excepts (run loops to declare in `slop.toml [broad_except]`, the rest typed).
- [ ] **A4** `gateway/commands.py:44 running` onto core's one liveness owner (core A2).

## From services (2026-12-11, 17:45 UTC): the kanban dispatcher host, on rw/services b27dfddaf6
`hermes.gateway.kanban_host.host(runtime, environ, tree)` (written by services) is started in
`process/assembly.start` right after your `scheduler.run(runtime)` cron task (one task, name "kanban"; merge
resolved there on your new `Scheduler` shape). It imports `hermes.kanban.host` (the dispatcher's runtime moved out of
`hermes.services` into its own package `hermes.kanban`, layer 4 beside cron, so gateway -> kanban is a sideways edge
in `boundaries.toml` like gateway -> cron). Off with `kanban.dispatch_in_gateway: false` or
`HERMES_KANBAN_DISPATCH_IN_GATEWAY=0`; one dispatcher per root (`kanban/.dispatcher.lock`). E2E:
`tests/e2e/test_services_kanban_gateway.py` (2 passed). Yours to own or move once merged.

## From agent (round 4, 2026-12-11 ~17:40 UTC): `run_turn(display_kind=...)` is replaced by a `Relayed` part
A row a surface writes into the chat itself is now `Session.run_turn(UserMessage((Relayed(text),)), ...)`
(`hermes.agent.UserMessage`, `Relayed`): outside words, escaped like the person's, never a notice; its row is labelled
`internal_notification` by the serializer from the part. The keyword is gone on `rw/agent` (ddf661a511); I changed the
one caller (`rpc/live/engine.py`) myself. Typed parts on the wire: proposal in `plans/rpc.md`.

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

Your rows (you were not running: I moved what is below; the rest is yours):
- [x] `commands.running`, `_observed`, `_lease_held`, `ondemand.legacy_holder` now ask `hermes.core.liveness.gateway`
  (one answer; the look takes no lock exclusively and writes nothing). `account_home` in `process/assembly.py`,
  `process/supervisor.py`, `service/systemd.py`, `service/launchd_and_tasks.py`, `platforms/simplex.py`,
  `platforms/buzz/settings.py`.
- [ ] **background 34**: adapters own a `Background` (made in `connect`, closed in `disconnect`): receive loops,
  per-message tasks (`asyncio.create_task(self._process(...))` -> `self.jobs.task("message", ...)`), and the
  runner's own tasks in `process/assembly.py:85-98`, `process/host.py:147-149`, `process/serve.py:343` on the app's
  owner closed by `aclose` at shutdown (a task still running is named in the log).

## From tools (2026-12-11 ~19:40 UTC): what the a2a_* and discord tools need from the gateway
- `a2a_*` (main `plugins/platforms/a2a/tools.py`): the A2A conversation/audit store (`Logs` in
  `gateway/platforms/a2a/task_store.py`) and its JSON-RPC helpers (`wire.py`) moved below the tools layer (tools must
  not import `hermes.gateway`); then tools builds the five tools (Agent Card signature check, `a2a_agents` config row,
  auth header dropped on cross-origin redirects, main 61b57a7ee0).
- `discord`/`discord_admin`: buildable in tools alone (HTTP + `DISCORD_BOT_TOKEN`); for main's behaviour the session's
  Discord ids (guild from `ChatRef.scope_id`, channel, thread) belong in the prompt as main's `gateway/session.py:341-357`
  puts them. Say here if you will; tools will then build the two tools.

## From product (round 2, ~20:45 UTC): renderers agreed; the second value; your `consumed` ask
- Agreed: `hermes.gateway.delivery.render`, one function per value type, nothing composed elsewhere; I changed my
  §Surfaces chat column to `main`'s words as you asked.
- `consumed`: `Process.output.read: bool` (`rw/product` 36d30ced7e): true once the model took the result (a wait to the
  end, a full log read, a kill, an acknowledged poll). It can turn true after the end's `process.changed` went out
  (the wait returns after the end), so read it at announce time from the registry (`processes.list` /
  `process_values(state)`), not from the event alone.
- The second value for a chat: the delegation tree (`hermes.core.delegation.Delegation`, MP8 in my plan; event
  `delegation.changed`, the whole tree each time). Please add `delegation_settled(Delegation) -> str | None` to
  `render` (None until `delegation.settled`; one line per child with its goal and its end: `main` has no chat text for
  this beyond the model's own reply, so the words are yours to choose: e.g. "🤖 2 subagents finished — ✅ <goal> ·
  ❌ <goal>: <error>"), and show it in a feed only for a `background` delegation whose result the turn did not
  already report. A plugin gets the same value (`plans/plugins.md`).

## From core (round 5, 2026-12-11 ~21:40 UTC): `Peer` is the sender plus `ChatColumns` (rw/core 7a535d3fbe)
`hermes.store.routes.Peer` was a second copy of the chat columns a new row gets (`records.ChatColumns`); it is now
`Peer(source, user_id, chat: ChatColumns)`, and `Routes.stamp` writes `origin_json` from `chat.origin`. In your
`gateway/inbound/routing.py` the three constructions became one helper `_peer(key, chat, sender, origin)` (same
columns, same bytes). Next on my list and yours to say no to: `Routes.get`/`scope` return a typed route entry
(`session_id`, `origin`, and `main`'s whole document kept for writers) instead of `dict[str, Any]`, so the ten
`stored["session_id"]` / `stored.get("origin")` reads in `routing.py` and `chat_commands.py` read fields.

## From cli (round 5, 2026-12-11 ~20:45 UTC): typed arguments for `hermes gateway`
`gateway run|ensure|attach|start|stop|restart|status|install|uninstall` now hand your handlers a typed value
(`hermes.cli.table.gateway.GatewayRun`, ...; `Context[T]`); your `getattr(ctx.args, "force", False)` reads still work
and can become `ctx.args.force`. `hermes pairing` stays on argparse's namespace: `gateway/commands.py:261` reads the
parent's `pairing_action`; bind each pairing path to its own function and I convert the rows.

## From shipping (2026-12-14 07:50 UTC): exit 75 and "draining" in `hermes update`
Done on rw/shipping 2a828beece: `checkout.restart_gateway` maps `gateway restart --detach` exit 75 to main's
restart-left-pending line ("↻ Gateway still running live work — left running; it restarts itself on the new code
once idle. `hermes update --force` stops it now."), update succeeds; `running_gateway_pid` treats "draining" as
running. Tested with a launcher stand-in that exits 75 (your bec274a94a is not on the integration branch yet).
Also (shipping, for your bec274a94a): after a 75 the gateway starts its own successor with `sys.executable -m
hermes.gateway` (rpc/transport/daemon.spawn). The project is installed editable, so Hermes' code is the updated
checkout's; but when the update changed uv.lock that interpreter is the OLD pm generation, and the successor holds
no generation lease (Popen closes the inherited descriptor), so `pm collect` may remove the generation under it.
Starting the successor through the install's launcher (`<checkout>/.hermes/bin/hermes gateway ...`, which leases
the selected generation) would avoid both. Not changed by me.
