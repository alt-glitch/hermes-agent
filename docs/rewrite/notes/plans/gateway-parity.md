# Plan: gateway-parity (helper of `gateway`)

Merge point: **c39be9f33e** (harness 104/104, platform differentials green at d505d01a40; ledger 125/218). Earlier: **c0267853b7** (`rw/gateway-parity`): harness 90/90 and every `test_platform_*_vs_main.py` green at a0d0472be8
(`_refs/tmp/gateway-parity/results-1/shard-90.log`, `shard-91.log`); ledger platforms 21 -> 111 of 218.

Branch `rw/gateway-parity` from `rw/gateway` 74535a169c; worktree `/home/dev/workspaces/_refs/wt2/gateway-parity`,
wrapper `/home/dev/workspaces/_refs/wt2/gateway-parity.sh`. Evidence: `/home/dev/workspaces/_refs/tmp/gateway-parity/`.
Run: `source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh; <wrapper> .venv/bin/python -m pytest
tests/differential/test_platform_capabilities_vs_main.py`. Show `main`'s side of one platform:
`<wrapper> .venv/bin/python _refs/tmp/gateway-parity/scripts/show.py <platform>`.

## Restated
The ledger's 175 "built" capability rows (`<platform>:<capability>`) have no comparison with `main`. One
table-driven differential harness drives `main`'s adapter (its interpreter, once per platform) and the
rewrite's against two instances of the same stand-in and compares what the platform received (the
fields that carry the capability) and what each side returned; inbound: one platform event through
`main`'s handler and the rewrite's reader, compared on media kind, mime, text and the file's bytes.
Rows map to `test_capability[<row>]` mechanically (`proofs()` reads `CASES` keys by `ast`).

## Harness
- `tests/differential/test_platform_capabilities_vs_main.py`: `RIGS` table, `MainRuns` (one `main` run per
  platform, a stand-in per case per side), `test_capability[<row>]`.
- `tests/differential/capabilities/harness.py`: `Step` (file / edit / delete / typing / react / inbound),
  `Rig`, the rewrite's driver (as `delivery.feed` calls the adapter), `MAIN_DRIVER` (as `main`'s
  `_deliver_media_attachments` and processing hooks call its adapter).
- `tests/differential/capabilities/<platform>.py`: `PLATFORM`, `CASES`, `RIG`; docstring says what is compared.
- `scripts/parity/surfaces/platforms.py` `proofs()`: capability rows -> the parametrized test.

## Rows proven (by platform; 90 at c0267853b7)
- signal 10 (df2def9c01), mattermost 9 (01886d5edf), bluebubbles 9 (df9212a43f), line 8 (17e8540085), photon 11
  (18a8b4d7f0, d22728bf55), email 4 (bd59205da5), whatsapp 12 (a6ae68c9a0), buzz 11 (e517515a7c), simplex 7
  (6b8f414dc0), whatsapp_cloud 9 (edfc373daa).
- telegram 14 (c87b3b4a34, c78ea5f73f; after merging rw/gateway 3720a75493 at 8f084e22e1): outbound
  image/voice/video/document, edit (final), delete, typing, reactions, drafts, inbound image/voice/audio/video/document.
- Main branch 02fe49a464 (rw/deps-all) merged at 39075ae766 (bot_api.py kept deleted; Bot Chat cwd
  `account_home(environ)`; uv.lock relocked); harness + SDK platform integration green after it. In progress:
  slack, matrix, discord, google_chat, teams (stubs ae2f72027d).

## Normalisations (each in the platform module's docstring)
- signal reactions: one reaction per sender per message: compared as what the user sees after each call.
- line: minted media token / preview name; whatsapp_cloud: multipart boundary and part order; buzz: event ids,
  temp file, relay port, inbound calls unordered; bluebubbles: `tempGuid`; mattermost: `main`'s websocket dial.
- main's hard-coded hosts pointed at the stand-in inside `main`'s process only (line's API hosts,
  whatsapp_cloud's `GRAPH_API_BASE`), as `main_home.py` does for slack_sdk.

## Rows left out, and why
- whatsapp_cloud:buttons: compared, differs: `main` sends two quick replies ("✅ Approve", "❌ Deny", one tap;
  984e6cb5b8 dropped the session/always tiers for WhatsApp's 3-button cap); the gateway hands the adapter four
  buttons, so it sends a list behind "Choose" (two taps). A gateway-runtime decision (see notes); `PENDING` in the
  module.
- telegram:buttons: labels, layout, callback data equal; the card text differs: the gateway's Markdown card renders
  the command block with a trailing newline and an extra blank line before "Why it was flagged"; `main` builds
  `<pre>cmd</pre>` (ad305bead5). Fix in `texts.approval_buttons_card` or a Telegram card renderer (lead).
- telegram:inbound:sticker: `main` attaches no file and gives the model words (`gateway/sticker_cache.py`,
  69aa35a51c: described once by vision, cached by unique id); the rewrite attaches the sticker as an image.
  Gateway runtime (`inbound/media.py`): build the sticker cache, or keep and write a REASONS row (lead).
- telegram:threads (and the same will hold for discord/slack/matrix): `main`'s row is `create_handoff_thread`
  (opens a topic/thread for a CLI handoff); the rewrite has no counterpart. Reply-into-topic is equal but proves
  something else, so not counted.

## Fixes (user-visible differences with `main`, fixed)
- photon: `react` takes back its previous tapback before the next (main 4fe5410d57; 👀 stayed beside 👍): 18a8b4d7f0.
- photon: 👀 while a turn runs (main 573c4e6511, opt-in `PHOTON_REACTIONS`); the registry had no working emoji:
  d22728bf55 (one line in `platforms/__init__.py`, the lead's registry).
- Intended (REASONS.md, a0d0472be8, d505d01a40): whatsapp sticker mime `image/webp` (main `unknown`); whatsapp
  Markdown on edits; Telegram inbound mime labels (`image/jpeg`, declared audio mime).

## Notes for the lead
- whatsapp_cloud approvals: offer only what fits WhatsApp's quick replies (Once/Deny as "✅ Approve"/"❌ Deny",
  main 984e6cb5b8), e.g. a button cap in `AdapterCaps` that `delivery.feed` respects; then move `PENDING["buttons"]`
  into `CASES`.
- `http_client.Web.lines` leaves its reader thread after the listen task is cancelled; it later writes to a closed
  loop (`PytestUnhandledThreadExceptionWarning` in photon's inbound cases).
- Ledger: the shards-stack run leaves 10 cli rows of the ratchet unproven at this head (base condition), so
  `ledger.py` exits 1 and does not write the ratchet; the 90 platform rows were added to it by hand (held ∪ proven).
