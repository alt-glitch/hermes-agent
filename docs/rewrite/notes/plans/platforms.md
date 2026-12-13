# Plan: platforms (`hermes.gateway.platforms`, every adapter but Telegram and loopback)

Lead id `platforms`. Worktree `/home/dev/workspaces/_refs/wt2/platforms`, branch `rw/platforms`, wrapper
`/home/dev/workspaces/_refs/wt2/platforms.sh`. Brief: FRESH.md + COMMON.md + the platforms kickoff. Scratch:
`/home/dev/workspaces/_refs/tmp/platforms/` (per-platform specs of `main` in `spec/<name>.md`, broken variants in
`broken/`). I own `src/hermes/gateway/platforms/` except `telegram/` and `loopback.py` (gateway lead's), the
`SPECS` rows for my platforms, and `tests/**/test_platform_*.py` with their stand-ins
(`tests/integration/<name>_standin.py`). Contract: top of `plans/gateway.md` (final at 7fb3541acc).
Budget: 55k lines for all adapters together.

## Interface table

Nothing outside the gateway imports an adapter. What the gateway sees:

| Name | One line |
|---|---|
| `hermes.gateway.platforms.SPECS` | one `PlatformSpec` row per platform (name, label, factory, env prefix, env, extra, tier, display) |
| `hermes.gateway.platforms.<name>:create(settings, home) -> Adapter` | each adapter's factory; its module imports nothing heavy until called |
| `hermes.gateway.platforms._plain.strip_markdown(text, keep_link_targets=)` | `main`'s plain-text rendering byte for byte (sms, bluebubbles, line, photon) |
| `hermes.gateway.platforms._web` (private to the package) | `Web(base, headers=, proxy=).request(...) -> Reply`, `.download`, `.lines` (streamed responses), `NotSent`/`Lost`, `write()` -> `Reply \| SendResult`, `multipart()`: stdlib HTTP for every adapter |

## Platforms

Order: users on `main` (Discord, Slack, WhatsApp, Signal, Matrix, Email first). Status: `todo`, `doing (<who>)`,
`done <commit>`. Lines = adapter source only.

| Platform | Status | Lines | SDK or not, why | Compared with `main` | Not checkable here |
|---|---|---|---|---|---|
| discord | done 071c9cc165, d6006b71b3 (merged 4d1831a7f2) | 1,724 | none: Gateway WebSocket (identify, heartbeat with zombie check, resume with replay buffered until RESUMED, 4004/4014 -> Fatal) over `websockets`, REST over `_web` paced by rate-limit headers; sends carry an enforced `nonce`, so `resolves=True`; `main` used discord.py | `main`'s real DiscordAdapter (discord.py 2.7.1 installed under `_refs/tmp/platforms/discord/site`) pointed at the same stand-in: 10 messages (DM, unmentioned channel, mention opening an auto-thread, follow-up in it, old thread with/without mention, free-response channel, reply, other-user mention, bot): same 7 admitted, identical keys under 3 key policies, chat ids, types, names, topics, sender, text; auto-thread key `thread:<msg>:<msg>` as `main`; rendering 420 replies equal; 8 integration tests | real Discord; not reproduced: voice channels, history backfill, channel prompts/skill bindings, model picker, `/thread`, `/skill`, thread renames, bot-tag continuation window (spec `spec/discord.md`) |
| slack | done 58a22cb1be (merged 8c2519e02b) | 1,465 | none: Socket Mode (`apps.connections.open` + `websockets`, envelope acks) and the Web API over `_web`; `main` used slack-bolt/slack-sdk | session keys: 45 events through `main`'s own handlers (network stubbed): drop decision, key under both policies, turn text all equal; mrkdwn: 642 replies equal to `main`'s `format_message` but one (GD-02 placeholder, intended); real gateway vs stand-in (7) | real Slack (`agents.sessions.setStatus` existence), upload URLs, Enterprise Grid, Slack Connect; not reproduced: Block-Kit-only text, forwarded/link-preview text, rich_blocks, feedback buttons, task cards, assistant titles, suggested prompts, reaction triggers, model picker (spec `_refs/tmp/platforms/spec/slack.md`) |
| whatsapp (bridge) | done e5d534a292, 44655b81c4 (merged f409403f61) | 1,230 | no Python SDK; `main`'s Node/Baileys bridge (`scripts/whatsapp-bridge/`, 17 runtime files) carried over unchanged as content: its Baileys pin wrote users' paired session files and its HTTP protocol/token file are shared with cron sends and `hermes whatsapp`; started, checked, stopped as `main` (pidfile, token rotation, start-time match, dies with the gateway) | 800 generated bridge events through `main`'s intake and key code: accept/drop, text, reply fields, session key all equal (DMs, groups, phone/LID/device/`+` forms, with and without mapping files, every policy); markup 3,015 inputs equal but `main`'s leaked `\x00FENCE0\x00` placeholder (GD-02, intended); 8 integration tests vs a fake bridge (`whatsapp_bridge_standin.mjs`) | real WhatsApp/Baileys, a real `npm install` of the bridge (packaging must ship `scripts/whatsapp-bridge/`), macOS/Windows lifecycle; not reproduced: voice wake words, polls for clarify, location sends, quoted bot media |
| whatsapp_cloud | done 8a9b4745a7 | 554 | none: Graph API over `_web`, webhook on `_http.serve` | 600 webhook messages vs `main`: accept/drop, text, reply fields, key equal (button taps excluded: `main` resolved them in the adapter, here the button id is the text); 4 integration tests (verify handshake, bad signature, Meta retry answered once, rate limit, `/new` buttons, media in/out) | real Meta, 24-hour window errors |
| signal | done cba39a6962 (merged bc0a627de9) | 824 | none: signal-cli HTTP daemon (JSON-RPC + server-sent events over `_web`) | styles: 3,026 replies/soups through `main`'s `markdown_to_signal`: identical text and ranges; 800 envelopes through `main`'s `_handle_envelope`: drops, text, reply fields, keys equal under both policies (DMs by number/UUID, groups, mentions, Note to Self, syncs, echoes, stories, receipts, edits, quotes, files) **except group keys: `keys.py` escapes the `:` of `group:<id>` (needs-from-gateway 10, blocking)**; 6 stand-in tests | real signal-cli, its error texts for a left group; not reproduced: attachment pacing notice |
| matrix | done 16868f7c48 (merged 28ea9528dc) | 2,667 (900 of it a Markdown-to-HTML converter: `main` used the `Markdown` package) | none: client-server API over `_web`. **E2EE not supported**: `python-olm` 3.2.16 has no wheel for Python 3.14 and its libolm source build fails here (no `clang++`), mautrix's crypto needs its own client; `MATRIX_E2EE_MODE=required` keeps Matrix down with the reason, `optional` serves unencrypted rooms with a warning, each encrypted room is named in the log | 32 events through `main`'s handler under both per-user settings: text, chat type, thread, replied-to equal; keys equal only after undoing the `:`/`%` escape (needs-from-gateway 10: every Matrix user starts fresh otherwise); HTML: 156 realistic replies render identically in Element, ~99.8% of 2,100 soups (rest: `main` leaking its markers, emphasis edges); 9 stand-in integration tests | real homeserver, Element rendering, voice transcoding, real media servers; **users with encrypted rooms on `main` lose them** (operator decision: a vodozemac-based or prebuilt-olm extra) |
| email | done 67db3dea04 | 815 | none: `imaplib`, `smtplib`, `email` (as `main`) | differential vs `main`'s `EmailAdapter` on one stand-in mailbox (14 mails: 9 turns, 5 refused; chat, sender, name, message id, turn text, reply-to, files; replies' To/From/Subject/In-Reply-To/References/body all equal); `From:` parsing and `Authentication-Results` verdicts 1000/1000 generated cases equal; key `agent:main:email:dm:<address>` (chat=sender, dm) | real IMAP/SMTP providers (Gmail app passwords, Outlook, Proton Bridge STARTTLS with self-signed certs, 163's IMAP ID), TLS modes (tests run `plain`), IPv4 fallback |
| mattermost | done 545d511abe | 319 | none: WebSocket + REST | 300 generated posts through `main`'s `_handle_ws_event`: admission, keys, chat fields, text equal; 4 integration tests | real Mattermost server |
| sms (Twilio) | done 13fe334031 | 216 (+40 `_plain.py`) | none: a signed form webhook (`hermes.gateway._http`) and one REST call (`_web`); `main` used aiohttp | `strip_markdown` vs `main`'s on 6 replies + 2,000 generated soups, both link modes: equal; key `agent:main:sms:dm:<E.164>` (chat=sender=From, dm, as `main`'s `build_source`); webhook form, signature (with and without the default port), echo and empty-body drops, `Messages.json` form and Basic auth read from `main`'s adapter and Twilio's docs | real Twilio (signature over the real public URL, 21610 opt-out codes, MMS), a TLS-terminating proxy in front of the webhook |
| bluebubbles | done b2cb97908e | 545 | none: REST + registered webhook | 600 webhook posts through `main`'s `_handle_webhook`: status, drops, text, ids, keys equal; 5 stand-in tests | real BlueBubbles Server; not reproduced: spoken wake word for voice memos |
| google_chat | done 389349f13c | 1,023 | Pub/Sub pull+ack, Chat API, OAuth, metadata server as plain HTTP over `_web`; optional `google-chat` extra = `cryptography==50.0.2` only (signing the service-account key; `main`'s extra was the gRPC Pub/Sub stack) | 500 seeded steps through `main`'s `_handle_pubsub_message`/`_build_message_event` with one persistent home: text and keys byte-equal for every message both took (150+), both group policies (`dm:spaces/X`, DM side thread, space thread, unthreaded per-user, 3 envelope shapes, slash, bots, membership, cards); users' `google_chat_thread_counts.json` kept; markup 800 texts equal but `main`'s NUL-placeholder leak (fixed); delivery judged by reading (gRPC: `main` cannot be pointed at a stand-in); 7 real-gateway tests | **HTTP push mode not served** (platform stays down with the reason); real Google accounts, Pub/Sub timing, gcloud user credentials' `chat.bot` scope |
| teams | done 63ba9efa9b (merged 52de3e616e) | 686 | Bot Framework REST over `_web`; RS256 by the optional `teams` extra (`PyJWT[crypto]==2.15.1`, `cryptography==50.0.2`, `main`'s pins; missing -> Fatal naming the extra) | 600 activities through `main`'s `_on_message` (its SDK 2.1.1 under `_refs/tmp/platforms/teams/site`): drops, text equal; keys equal after undoing the `:` escape (every Teams id holds `:`: item 10); 6 stand-in scenarios | real Azure AD/Bot Framework; not done: private-address check on attachment URLs, meeting-summary writer (external plugin) |
| line | done 11c688da6c | 640 | none: signed webhook + Messaging API | 2,011 texts through `main`'s stripping identical; 600 events through `main`'s `_dispatch_event`: drops, text, ids, keys equal except rooms (keyed `group`, `main` `room`: needs-from-gateway 10); 6 stand-in tests incl. the "Get answer" button flow | real LINE platform, quota errors; button texts English only (`main` localized) |
| simplex | done e4d5d8e281 (merged dddc6ab8d0) | 495 | none: WebSocket to the simplex-chat daemon | 1,200 chat items (contacts, groups, allowlists, own items, file transfers): text, file paths, types, keys equal; group keys differ only by the `group:<id>` escape (item 10); `/_send` targets byte-equal | real simplex-chat daemon |
| irc | done 6d7bf5a4b3 | 276 | none: asyncio streams (as `main`) | lines per reply vs `main`'s `_strip_markdown` + byte split on 1,501 cases and 3 targets: equal; registration (433 -> `nick_`), PING, JOIN, `nick:` addressing, `/me`, CTCP read from `main`; keys `agent:main:irc:dm:<nick>`, `agent:main:irc:group:#chan:<nick>` (per-user, as `main`'s `build_source`) | real networks (Libera, OFTC, ZNC), TLS on 6697 (tests run plain), NickServ, server flood limits |
| ntfy | done 342758dedf | 160 | none: one JSON-lines stream and one POST (`_web.lines`); `main` used httpx | read `main`'s adapter: stream URL `?poll=false` (no `since`: messages published while disconnected are not answered, as on `main`), echo tag, 401/404 final, Bearer vs `user:pass` Basic, `X-Markdown`; key `agent:main:ntfy:dm:<topic>` (chat=sender=topic); display tier none (global defaults, as `main`'s entry has no `display_tier`) | ntfy.sh itself, its rate limits (429 body shapes), attachments |
| raft | done d9ff61e708 | 315 | none; starts `raft agent bridge` (no Hermes secrets passed) | 1,500 wakes and 1,500 activity events: same verdicts (intended: an object-valued `status` refused cleanly; `main` crashed with `TypeError` and answered with it) | real Raft; activity events need agent hooks (item 15) |
| a2a | done cfb9cc216a | 1,274 | none | task-text extraction and framing on 600 messages, token parsing, `Host` checks, browser refusals, push signatures, task shapes equal; conversation logs and audit file formats kept | not done: forwarding to other served profiles, Agent Card skills from the live registry, outbound client tools (tools, not the adapter); push callbacks re-resolve DNS at connect (a TOCTOU on the private-address check) |
| buzz | done 1649ee3b91, 38036ffc76 | 1,343 | none: `main` signed with its own pure-Python secp256k1; the rewrite's BIP-340 signer matches BIP test vectors 0 and 1 and `main`'s auth events, npubs, nsecs on 40 keys | 1,200 relay events: text, thread, reply fields, keys equal; `<home>/buzz/channel-cursors.json` format kept | real relays; HTTPS-metadata file attachments not checked end to end |
| photon | done b6cfec5406 | 723 + 351-line Node sidecar | Photon's SDK `spectrum-ts` is TypeScript-only: a Node sidecar the gateway starts/stops, written fresh (loopback protocol internal to us); `package-lock.json` and `package.json` pins carried over (they decide the SDK build); users' `.env` and `auth.json` (`credential_pool.photon_project`) still read | 1,000 sidecar events: text, file counts, reply fields, keys equal under both group settings; reply text equal (`strip_markdown`); `npm ci` from the pins succeeded here | real Photon (fake credentials refused: exit 78 -> stays down with the reason); not done: mixed text+attachment bubble patch, stream watchdogs, stale-sidecar reaping, `photon-sidecar.json` for out-of-process senders, polls, effects; `hermes photon setup` is the CLI lead's |
| webhook (generic inbound) | done f9d3e3101a | 890 | none | 300 template renders, 400 filter evaluations, 600 signature checks (every scheme), chat ids equal to `main`'s | **not available**: posting answers to another platform (agent runs refused, `deliver_only` 502), `cron_job` routes (501), route skills/toolsets/coalesce/mirror_to_session (run without), silence markers; real GitHub |
| msgraph_webhook | done c2450bc7b3 | 282 | none | 500 notifications: intake, message id, chat, text equal | real Graph; notifications not handed to the teams-pipeline plugin |

Not in scope: `api_server` and `relay` (gateway lead), catalog platforms (`feishu`, `dingtalk`, `wecom`, `weixin`,
`qqbot`, `yuanbao`, `homeassistant`: plugins outside `main`'s tree).

## Slices

| # | Slice | Judge | Commit |
|---|---|---|---|
| 0 | merge `rw/gateway` (700733dace); `_web.py` shared stdlib HTTP | adapters' stand-in tests | 5b3a6a8a4c, 7658db4acd |
| 4 | irc | `test_platform_irc.py` (real gateway vs `irc_standin.py`), `test_platform_irc_lines.py` (GD-01 bytes + CR; broken: `irc-gd01.txt`), `test_platform_irc_vs_main.py` | 6d7bf5a4b3 |
| 3 | ntfy | `test_platform_ntfy.py` (3, real gateway vs `ntfy_standin.py`: answer, replay after a dropped stream, echo, 401) | see git log |
| 2 | sms, `_plain.py` (plain-text rendering shared by sms/bluebubbles/line/irc/photon), `tests/integration/platform_world.py` | `test_platform_sms.py` (4, real gateway vs `twilio_standin.py`), `test_platform_plain_vs_main.py` | 13fe334031 |
| 5 | helpers merged: discord+mattermost (A), slack (B), whatsapp+whatsapp_cloud (C), matrix (E), signal+bluebubbles+line (D), teams+webhook+msgraph_webhook (F), google_chat (H), simplex+photon+buzz+a2a+raft (G); Photon sidecar in package data | each platform's `test_platform_<name>*` (integration vs stand-in, property with broken variants under `_refs/tmp/platforms/broken/`, differential vs `main`) | c997b9350a, 8c2519e02b, 9a6fe0ce33, f409403f61, 4d1831a7f2, bc0a627de9, 28ea9528dc, 52de3e616e, 389349f13c, dddc6ab8d0, d9c9a42a68 |
| 1 | email | `tests/integration/test_platform_email.py` (4, real gateway vs `email_standin.py`), `tests/property/test_platform_email_sender.py` (GD-14; broken: `_refs/tmp/platforms/broken/email-gd14.txt`), `tests/differential/test_platform_email_vs_main.py` (2) | 67db3dea04 |

## Needs from gateway

(platform, `main`'s behavior, proposed optional field)

1. **All platforms with `home_env`** (email `EMAIL_HOME_ADDRESS`; Matrix `MATRIX_HOME_ROOM` and others to come):
   `config.platform_settings` reads only `<PREFIX>_HOME_CHANNEL` (`config.py:84`), so `PlatformSpec.home_env` is
   used by `/sethome` but never read back (and `main`'s home defaults: IRC's home is `IRC_CHANNEL`, ntfy's the
   topic, when no home is set, `_env_enablement` `home_default`): an email user's `EMAIL_HOME_ADDRESS` is ignored, the first mail gets
   the "No home channel is set" nudge and cron deliveries have no target. `main`: `gateway_env.py` `home_step(
   Platform.EMAIL, "EMAIL_HOME_ADDRESS")`. Fix: pass `spec.home_env` into `platform_settings` (no new field).
2. **email, unknown senders**: `main` ignores mail from a sender it does not authorize unless the platform block
   says `unauthorized_dm_behavior: pair|decline` (`plugins/platforms/email/adapter.py:784-820`, docs `email.md`
   "No allowlist set → unknown senders are ignored silently"). The rewrite's default is `pair` unless an
   allowlist is set, so a stranger who mails the inbox gets a pairing code by mail. Proposed:
   `PlatformSpec.stranger: str | None = None` (the default `unauthorized_dm_behavior` for the platform; email
   `"ignore"`), read by `_assemble._stranger_policy` before its last rule.
3. **email, allowlist case**: `main` folds `EMAIL_ALLOWED_USERS` and `GATEWAY_ALLOWED_USERS` entries to ASCII lower
   case before comparing (`adapter.py:796-803`); the adapter already folds the sender. The rewrite's `Access`
   compares exactly, so `Alice@Example.com` in the list no longer admits `alice@example.com`. Proposed:
   `PlatformSpec.fold_ids: bool = False` (email `True`): `Access.build` ASCII-folds list entries.

4. **Webhook platforms under one gateway for every profile** (sms, whatsapp_cloud, line, teams, bluebubbles,
   msgraph_webhook): `main` binds one listener in the default profile and forwards `/p/<profile>/<path>` to the
   named profile's adapter (`gateway/platforms/shared_ingress.py`, `bind_listener`), so a second profile's SMS
   number needs no second port. Here each adapter binds its own `host:port` in `listen`; a second profile with
   the same port fails to bind and stays down. Proposed: an optional `Adapter.routes() -> Mapping[str, Handler]`
   (or `PlatformSpec.webhook_path`) the gateway mounts on its API listener under `/p/<profile>/` when the
   profile is not the default, instead of calling the adapter's own bind.

5. **Token lock identity** (irc): the lock key is `settings.token` or the first `PlatformSpec.env` value, so IRC's
   lock is per server; `main` locked `server:nickname` (two bots on one network under two profiles). Proposed:
   lock on `Identity.id` when the adapter has no token (`PlatformSpec.lock_on_identity: bool = False`).
6. **Case-folded ids** (irc nicks, as email addresses in item 3): `main`'s IRC `allowed_users` matched nicks
   lower-cased. Same proposal as item 3 (`fold_ids`).

7. **slack** (helper B's report, `main` lines in `_refs/tmp/platforms/spec/slack.md`): (a) lock on
   `SLACK_APP_TOKEN`, not the bot token (`PlatformSpec.lock_env`); (b) with `command_prefix="!"` any `!word` is
   taken as a command ("Unknown command" for `!nice work`); `main` takes only known names; (c) the sink returns
   after media download and speech-to-text, but Slack redelivers what is not acked in 3 s: the sink should return
   at ledger admission; (d) an unaddressed thread reply where a route for that thread exists should be admitted
   (`main` A:4178); (e) optional `Inbound.context`/`Inbound.prompt` for channel prompts, thread history on first
   mention, skill bindings; (f) working reactions (👀 then ✅/❌) never requested from `react`; (g) Slack's native
   streaming (the stream is the final message) does not fit draft-then-send; (h) approval card rewritten after a
   click ("✅ Approved once by {user}"); (i) private slash replies ride on `ReplyTarget.reply_to`, so
   `reply_to_mode: off` makes them public; (j) `SLACK_HOME_CHANNEL_NAME`/`_THREAD_ID` not read.

8. **whatsapp** (helper C): (a) the token lock takes the first env value, `WHATSAPP_ENABLED` = "true", so every
   profile shares one lock (`main` locked the session directory, `adapter.py:1001`): same proposal as item 5;
   (b) `WHATSAPP_ENABLED=false` still configures the platform (the adapter then raises `Fatal`; `main`'s
   `gateway_env.py:8-19` disabled it): optional `PlatformSpec.enable_env`; (c) `_access` must match allowlist
   entries across phone/LID, `+`, spaces and device forms (`authz_mixin.py:177-186,947-949`) and treat
   `WHATSAPP_GROUP_ALLOWED_USERS` as group JIDs admitting every participant (`:36,639-674`); (d) a DM's chat id
   is the canonical number (key) but replies need the JID: stored in `scope_id="lid"` for now; proposed optional
   `ChatRef.address`; (e) quoted bot messages need the gateway to record sent parts durably (`main`'s
   `rich_sent_store.py`); (f) `_http.serve` reads 64 MB before the handler, `main` capped Cloud webhooks at 3 MB:
   a `max_body` argument.

9. **discord/mattermost** (helper A): (a) reactions: `react` is never called; `main` puts 👀 at turn start then
   ✅/❌ (Discord `DISCORD_REACTIONS`; same as 7f); (b) access the adapter cannot see: `DISCORD_ALLOWED_ROLES`
   (`main` set `role_authorized`, `authz_mixin.py:909`), `DISCORD_ALLOWED_CHANNELS` as a channel grant,
   usernames in the allowlist, `<PREFIX>_ALLOW_BOTS`: proposed optional `Sender.authorized: bool | None`; (c) the
   sink returns nothing, so an unauthorized slash command gets no ephemeral refusal and an unauthorized mention
   still marks a thread joined: proposed sink result admitted/dropped; (d) `ChatRef` lacks `parent_chat_id`,
   `auto_thread_created`, `auto_thread_initial_name`, `channel_prompt`, `channel_context`; `Command` lacks
   arguments; (e) `DISCORD_REPLY_TO_MODE` not read by `config.py`, `"all"` not supported; (f) an oversized file's
   notice is the gateway's generic one, not `main`'s naming size and limit.

10. **Session keys that do not match `main` (blocking for existing users; gateway's `keys.py`):** every Matrix key
    (room and user ids hold `:`) and every Signal group key differ from `main`'s stored keys, so those users'
    conversations start fresh after the move. `keys.py` says nothing parses a key back, so the escape buys only
    protection from a crafted collision; recommended: drop the escape (byte-identical to `main` for every id),
    or migrate stored keys. (a) Signal
    groups: `main`'s chat id is `group:<base64>` and its key `agent:main:signal:group:group:<id>:<uuid>`; `_part`
    escapes the `:`, so every Signal group conversation would start fresh. Proposed: leave a part unescaped when
    it matches the platform's fixed id shape (`group:` + base64 for signal), or escape only parts holding `%`
    or a `:` that `main`'s keys could not round-trip (Matrix ids). (b) LINE rooms: `main` keys them `room`;
    `ChatType` has no `ROOM`: add `ChatType.ROOM = "room"`.
11. **signal/bluebubbles/line** (helper D): (a) `config._home` splits on `:`, so `SIGNAL_HOME_CHANNEL=group:<id>`
    becomes chat `group`, thread `<id>`; (b) `_access` reads `SIGNAL_GROUP_ALLOWED_USERS` as user ids; on `main`
    it holds group ids and gates no user (`authz_mixin.py:36` is Telegram-only); with `*` it admits every member
    of any group, and set to anything it silences pairing; (c) BlueBubbles sends each paragraph as its own bubble
    and LINE packs up to 5 bubbles into one reply call, without ` (i/n)` markers (`main` A:389-392, A:868-897):
    proposed `AdapterCaps.paragraph_parts`, `AdapterCaps.indicators=False`; (d) AAC voice notes re-encoded to
    `.m4a` on `main` (Signal A:99-132): let `fetch` return a corrected type; (e) no stop event reaches adapters,
    so LINE cannot show `main`'s "interrupted" text for a held answer; (f) Signal locks on the daemon URL (first
    env value), `main` on the account (item 5).

12. **matrix** (helper E): (a) `main` counted message length in UTF-8 bytes (`adapter.py:293-315,634-637`):
    proposed `Length.UTF8` (15,000 chars declared meanwhile; long CJK replies split less often); (b) `!` commands:
    every `!word` is a command (`_runtime.py:205`), `main` passed unknown ones to the model, and `register` gets
    only the 6-entry menu (`_runtime.py:56`) so an unmentioned `!sethome` in a room is dropped; (c) no "stop
    typing" in the contract (cleared after each send); (d) processing reactions (as 7f/9a); (e) `config._home`
    splits `!room:server` at `:` (`config.py:131-134`; as 11a); (f) invites: the adapter calls the gateway's
    access check and pairing store directly to decide which invites to join; a public "may this user use the
    bot" check is needed.

13. **teams/webhook/msgraph_webhook** (helper F): (a) webhook and Graph events must be trusted inbound: `main`
    always authorized them (`gateway/authz_mixin.py:888-890`); here they are denied unless
    `WEBHOOK_ALLOW_ALL_USERS`/`MSGRAPH_WEBHOOK_ALLOW_ALL_USERS` is set: proposed `PlatformSpec.trusted=True`;
    (b) a `webhook` chat type (`main`'s `agent:main:webhook:webhook:…`); (c) delivering an answer to another
    platform's adapter (`webhook.py:1056-1091`); (d) firing a cron job by reference (`webhook.py:617-647`);
    (e) route skills/toolsets on an inbound (`webhook.py:404-417,670-686`); (f) silence filtering shared with cron;
    (g) a durable per-inbound record of where its answer goes (in memory today: refused after a restart);
    (h) a sink result "duplicate" (`main` answered 200 `duplicate`, here 202); (i) a per-platform route on the API
    listener for Google Chat's HTTP mode (`api_server.py:1460-1470`).

14. **google_chat** (helper H): (a) HTTP push mode: `main` served `POST /api/platforms/google_chat/events` on its
    API server (`api_server.py:1458-1493,1576`) checking a Google-signed ID token: proposed
    `PlatformSpec.callback_path` + `Adapter.callback(request, sink) -> Response` routed by the API listener
    (also 13i, and item 4); (b) `/setup-files` was answered by the adapter for allowlisted senders
    (`adapter.py:922-948`): proposed `Adapter.command(inbound) -> bool` after access is granted; `main`'s
    `--client-secret` command (`oauth.py`) needs a CLI home; (c) clarify prompts with choices were a Cards v2 card
    on `main` (presses never handled): kept as text.

15. **a2a/raft/photon/buzz** (helper G): a2a: (a) mark the final reply on `Outbound` (`main` resolved a task only
    on the final send; tool progress, interim and long-running messages are off for A2A meanwhile, and its
    length limit raised so one reply is one send); (b) a turn-outcome hook (failed/cancelled tasks); (c) a flag
    that the adapter authenticated peers itself (`main` did; without it a pairing code lands in the task, tests
    set `A2A_ALLOW_ALL_USERS`; same shape as 13a `trusted`); (d) the client port of each request for the Linux
    user check. raft: (e) an "internal" mark on wakes so the allowlist does not apply (tests set
    `RAFT_ALLOWED_USERS=raft-bridge`); (f) queue rather than interrupt a busy turn; (g) agent hooks for tool-call
    activity events; (h) `RAFT_PROFILE` passed through to the terminal. photon: (i) processing reactions (as 7f),
    polls for clarify. buzz: (j) npub allowlist entries (ids compared exactly, item 3).

## Suggestions for the operator

- irc (intended, a defect fixed): a reply holding a bare CR was written raw by `main` (`split("\n")` only), and a
  CR ends an IRC protocol line, so model text after it reached the server as a command. The rewrite splits lines
  on CR too. Judge: `tests/property/test_platform_irc_lines.py` (`@example("hi\rQUIT :bye")`). To add to
  `contracts/intended/REASONS.md` with the overall lead.
- whatsapp (kept from `main`): `dm_policy: open` drops allowlisted senders unless allow-all is set; Cloud with no
  allowlist and no allow-all drops every DM silently; a Cloud `reply_prefix` only shrinks the budget and is never
  sent; the bridge's `/messages` empties its queue on read, so a crash between poll and admission loses messages.
- whatsapp (intended, need REASONS rows): edits render Markdown (`main` sent raw Markdown on edit, `adapter.py:1240`,
  against its docs); the Cloud adapter checks the token at connect and stays down with the reason (`main` started
  and failed every send); a bridge left running is stopped by pidfile and restarted, never adopted; a Cloud
  webhook Meta retries after a restart is answered once (durable ledger; `main` deduped in memory only, GD-04).
- discord: a bare mention in an auto-thread channel opens a thread on `main` and answers nothing; the rewrite
  opens none. A failed auto-thread creation: the turn runs and its reply is refused (`main` warned and skipped
  the turn); a restart between admission and the thread's first write loses the reply.
- discord (intended, needs a REASONS row): a fence line straight after a table ends the table; `main` read it as
  a row and lost the fence. mattermost (intended): a 429 is waited out; `main` swallowed it and lost the post.
- table rendering is written twice (Telegram, Discord); could be one `platforms/_markdown.py`.
- signal (kept): with `require_mention`, a mention carrying only the bot's UUID is not noticed. bluebubbles (kept):
  a flat payload's `guid` is read as the chat id. line (kept): files served only from the temp dir, `/tmp` or
  HERMES_HOME; audio always sent with duration 1000 ms.
- signal (intended): `"#\n## Title"` no longer duplicates text (`main`: `## TitleTitle`); mention offsets in
  UTF-16 as Signal counts them; unregistered recipient = gone; an account the daemon does not serve keeps Signal
  down with the reason. bluebubbles (intended): read receipts only for admitted chats; a wrong password at
  connect keeps it down with the reason.
- `tests/property/test_platform_slack_format.py::test_every_cut_part_fits_once_rendered` failed once in helper D's
  run (not reproduced in 4 later runs): a rare counterexample to chase.
- matrix (kept): an unclosed `<script>` in prose hides the rest of the HTML; `$…$` inside code rendered as maths;
  `[^1]: x` becomes a link; the bot's name as a plain word counts as a mention; thread replies always carry
  `is_falling_back: true`; model raw HTML passed through unbalanced.
- matrix (intended): three cases where `main` showed its internal markers as text are fixed; the sync cursor is
  saved after the gateway took the batch (a crash replays it, answered once; `main` could lose it); password
  login once per process; approval buttons are reactions on the bot's message with `main`'s legend.
- teams (kept): messages cut at 4,096 characters (`main` declared 28,000 but its `send` cut at the default).
  teams (intended): a bad client secret keeps Teams down with the reason; replies go to the service URL of the
  conversation's last verified activity; file replies work (`main`'s called `activity_sender`, absent in SDK
  2.1.1, so every file reply failed once a conversation was seen).
- simplex (intended): a file send the daemon refuses is reported refused (`main` reported success); text sent with
  the socket down is refused (`main` reported it sent). A file-only message whose transfer stalls gives the agent an
  empty turn (`main` dropped it). buzz (kept): 👀 on every dispatched message; its mention-recovery retries.
- plain-text platforms: `main`'s `strip_markdown` also removes `*`/`_` pairs inside fenced code (`a*b*c` in a
  fence reaches the phone as `abc`); kept byte for byte (differential test), listed as a likely defect.
- email: a voice or video file the agent names is attached by the rewrite (the runtime sends a kind the adapter
  lacks as a document); `main`'s base class sent a text notice instead (`base.py:2905-3041`), which reads as a
  default no one chose for email. Kept the attachment; listed here in case it should be the notice.
- email: attachments are named with RFC 2231 parameters (`add_header(..., filename=)`); `main` wrote
  `filename={name}` unquoted (`adapter.py:459`), so a name with spaces or `;` reached the recipient cut short.

## Progress log

- End of run 1 at d9c9a42a68: all 22 platforms in scope in `SPECS` (24 rows with telegram and loopback); adapters
  18,898 lines (budget 55k; matrix 2,667, discord 1,724, slack 1,482, buzz 1,343, a2a 1,274, whatsapp 1,230,
  google_chat 1,025, webhook 890, signal 824, email 815, photon 723, teams 686, line 640, whatsapp_cloud 554,
  bluebubbles 545, mattermost 319, raft 315, irc 276, msgraph_webhook 282, sms 216, ntfy 181, simplex 495,
  `_web` 251, `_plain` 40). Every `platform`/`gateway` integration, property and e2e test passes (333;
  `_refs/tmp/platforms/suite-final.txt`), every `test_platform_*_vs_main` differential passes with
  `HERMES_BASELINE` (35; `diff-final.txt`). Optional extras added: `teams`, `google-chat`.
  Next: the gateway items above (10 first: stored keys), Matrix E2EE (operator decision), Slack's rare format
  counterexample.

- At 52de3e616e (18 platforms in `SPECS`): adapters 13,708 lines (`src/hermes/gateway/platforms` without
  `telegram/` and `loopback.py`). Every `platform` and `gateway` integration/property/e2e test passes at 28ea9528dc
  (215, `test_gateway_session.py` deselected: base problem below). Judge `capture.py check --only
  cli,outputs,home,db`: `MATCH: 456 of 461` (the same 5 non-gateway misses the gateway lead recorded).

- Base problem (not this branch): `tests/property/test_gateway_session.py` fails at `rw/gateway` 700733dace itself
  with `--hypothesis-seed=65381854570146913467269819662698996158` (`chats_run_in_arrival_order` after a crash
  with held bursts); helper A saw another counterexample (seed 169520796648345938519882360883106315235, steer-mode
  burst/crash). Gateway lead's.

- Start: merged `rw/gateway` 700733dace into `rw/platforms` (5b3a6a8a4c; conflicts in `contracts/intended/REASONS.md`
  kept both sides, `packages/wire/src/contract.ts` regenerated with `python -m hermes.rpc._tsgen`).

## From agent (2026-12-11, rw/agent aa6029bfa8)
- `tests/integration/test_platform_line.py::test_a_picture_in_and_a_picture_out` failed on the main branch: a chat
  picture now reaches the turn (`Session.run_turn(images=)`), so on a text-only route the model's first user text is
  `main`'s vision description, then the message's own `[image]`. I changed the one assertion to that (startswith
  "[The user sent an image~", endswith "[image]"); the rest of the test is yours as it was.

## From deps (2026-12-11 ~15:50 UTC): adapters move onto the SDKs `main` uses
The operator's rule (FRESH.md item 6): same library as `main` for the same job; never hand-write a protocol. Deps
helpers will move, one at a time, slack (slack-bolt/slack-sdk), discord (discord.py), matrix (mautrix), teams
(microsoft-teams-apps) and google_chat (google-auth, google-api-python-client, google-cloud-pubsub) onto `main`'s SDKs,
on branches `rw/deps-<platform>`, keeping the `Adapter` interface and everything a user sees (brief:
`plans/deps-platforms.md`). Already on `rw/deps`: TLS through `hermes.core.tls` (90b3790a1e), the webhook server on
aiohttp (db3276d9f5), Matrix's `formatted_body` on Markdown (ef0149065c). If you resume, leave those directories to
the helper working on them and write here first.
