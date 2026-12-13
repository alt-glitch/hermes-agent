# Bug classes: gateway-delivery

Slice: `git log -i -E --grep='^fix\((gateway|telegram|slack|discord|matrix|whatsapp|feishu|relay|groups|signal|bot-mode|bot-screen|api|photon|weixin|qqbot)\)'`
in `/home/dev/workspaces/_refs/hermes-baseline` = 6,615 commits, 2026-02-26..2026-12-10. Recurrence counts
below are grep matches on subjects (`/tmp/gd_all.txt`, noisy, shown as `~N`). Read them as orders of magnitude.

How to rerun the repros (every "confirmed" below):
```
T=/home/dev/workspaces/_refs/tmp; PY=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/test-environment/gen-06b6e314ce5f4a1c8e2afbdf637a155b/venv/bin/python
cd /home/dev/workspaces/_refs/hermes-baseline && HERMES_HOME=$T/gdhome HERMES_RUNTIME_DIR=$T/gdrt PYTHONPATH=$T/hyp:$T/gd:. $PY $T/gd/repros.py 2>/dev/null | grep ^GD
```
Hypothesis 6.170.40 is installed with `uv pip --target $T/hyp`, outside every Hermes environment. Property harnesses:
`$T/gd/prop_chunk.py`, `$T/gd/prop_mdv2.py` (+ `mdv2.py` spec-model validator), `$T/gd/prop_stream.py`.

---

## GD-01: Markdown-aware message splitting
- Invariant: every chunk fits the platform limit. A fenced block that is split shows the same code in the
  next message, byte for byte, including indentation. Joining the chunks gives back the input, apart from
  the fences and `(i/n)` indicators the splitter adds.
- Recurrence: ~118, 2026-03-15..2026-12-01. f47c6aac80 keep pipe tables intact across chunks; 71f649932d table
  rows stay whole when a long row follows short ones; f236387606 a table row that fits stays whole in
  continuations; ba7bfeadb1 never send a closing silence marker alone; 757dd78415 a bare closing fence is not
  sent alone; e4ec5c2ce2 + 60b4d2ffd1 escape the chunk indicator and reserve room for it; 46b98cec66
  four-backtick fences stay whole; fe20cfeb06 a punctuation-dense edit splits into a handful of messages, not
  thousands; 8394118739 one streamed reply never opens more messages than the split cap.
- Root cause pattern: one ad hoc scanner (`rfind` newline/space, then retreat guards for backticks, links and
  tables) has no model of the Markdown block it cuts. Each construct was patched in on its own, and
  `lstrip()` was applied to all content alike.
- Lives in: `gateway/platforms/base_chunking.py:chunk_markdown_message` (via `BasePlatformAdapter.truncate_message`,
  used by Discord, Slack, Matrix, Mattermost, Teams, WhatsApp, BlueBubbles, SMS, Signal and parts of Telegram).
- Property test: Hypothesis. Generate token soups of words, newlines, indented lines, fences with language tags,
  inline code, links, pipe tables, emoji (UTF-16), backslashes, and `max_length` in [20, 4096], with `len` or
  `utf16_len`. Assert: (a) `len_fn(chunk) <= max_length`; (b) every chunk has balanced fences; (c) after
  removing indicators and the synthetic fence close/reopen, the concatenation equals the input, with
  whitespace kept inside fences. `$T/gd/prop_chunk.py` already checks (a) and the weak non-whitespace form of (c).
- Formal model candidate: no (pure function).
- Counterexample in baseline: **confirmed**. (1) Python split at Discord's 2000 limit: each continuation chunk
  begins `return process(event)` where the input had `        return process(event)`. `base_chunking.py:125`
  calls `remaining[split_at:].lstrip()` inside a fence, so code is re-indented wrongly (`GD-01 continuation
  chunk bodies`). (2) Hypothesis shrink: `chunk("aaaacccccc```py\naaaccc", 21)` gives a 22-char chunk
  (`GD-01 max_length=21 chunk lens: [11, 11, 15, 22]`). The headroom floor at `:61-62` breaks the length
  contract at small limits. At limits of 100..600 with line-start fences, 3,000 examples pass.
- Design that removes it by construction: parse into a block list (paragraph, fence, table, list item) once.
  Pack whole blocks, and split only an oversized block, by its own rule (a fence splits by lines with no
  stripping and is re-wrapped; a table splits by rows with its header). Compute the length budget from the
  rendered form.

## GD-02: Per-platform markup conversion and escaping (MarkdownV2, Signal styles, mrkdwn, HTML)
- Invariant: for any model output, the converted text is valid input for the platform's parser (no
  "can't parse entities", no raw syntax shown), and the visible text equals the source text with the markup
  removed.
- Recurrence: ~96, 2026-03-15..2026-12-01. 5f7b1e2d65 anchor the fenced-code regex so inline ``` isn't mangled;
  3480de0402 match CRLF closing fences; c82abc309a widen fence anchors to mid-line and indented blocks;
  be00c0a085 keep bold/italic across split messages; 852d3bc109 split replies never gain markers, bold splits in
  linear time; 6c1e913bb0 read inline code spans by backtick-run width; 84654bcb8a an escaped mark in a bare URL is
  never an emphasis closer; c238025571 + 6b41b2cfcc (signal) fences of any length; 486449f268..481d56d3f0 (6
  commits) keep math out of the rich `$` currency escape.
- Root cause pattern: a pipeline of regex passes over the same string, with NUL placeholders stashing done regions
  (`telegram_markdown.py:327-439`). Each pass sees the residue of the earlier ones, and each platform repeats the
  pipeline with its own regexes.
- Lives in: `plugins/platforms/telegram/telegram_markdown.py:to_markdown_v2`, `telegram_split.py`,
  `plugins/platforms/signal/*`, `plugins/platforms/slack/adapter.py` (mrkdwn), `plugins/platforms/matrix/adapter.py:_markdown_to_html`.
- Property test: Hypothesis, differential against a spec-model parser for each target grammar
  (`$T/gd/mdv2.py` is a 70-line MarkdownV2 validator). Generate Markdown token soups (emphasis runs, ``` and
  `` ` `` spans, links, quotes `>`/`**>`/`||`, tables, `$` math, backslashes, CRLF). Assert
  `validate(convert(s))` passes and `strip_markup(convert(s)) == strip_markdown(s)`. Also: convert-then-split
  equals split-then-convert, chunk by chunk.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed (narrow)**. `to_markdown_v2("\n> word\n- item\x00PH0\x00")` returns
  `'\n> word\n\\- item> word'`. A literal placeholder token in the input is replaced by an earlier stash, which
  duplicates content and leaves an unescaped `>` (`GD-02`). Without NUL in the input, 3 runs × 20,000 examples
  found nothing (after the validator accepted `>>` nesting and the `||` expandable-quote terminator).
- Design that removes it by construction: parse Markdown once into an AST (CommonMark), then render per
  platform from the AST. No string-level placeholders. Splitting works on the AST (shared with GD-01).

## GD-03: Session-key encoding is a lossy colon-join
- Invariant: two different conversations (platform, scope, chat, thread, participant, profile) never share
  a session key, and every consumer that decodes a key gets back the exact chat and thread it was built from.
- Recurrence: ~40, 2026-03-04..2026-12-09. e39de2e752 match `_quick_key` to `_generate_session_key` for WhatsApp DMs;
  06a7d19f98 isolate group sessions per user; 10deb1b87d canonicalize WhatsApp identity in keys; 21260c3281
  carry the profile in adapter-derived keys; bdb38e3fc6 parse named-profile namespaces; c07708671d every adapter
  session key goes through one seam (+lint); b2720d5f8b a legacy key "keyed by a chat id containing ':'"
  survives migration; 1044d9f25d /stop interrupted a sibling participant's run in a per-user thread;
  adc5c561df /resume could take over a co-member's per-user session.
- Root cause pattern: the key is `":".join(parts)` with optional, positional parts and no escaping
  (`gateway/session.py:789-798`). The decoder `_parse_session_key` assumes fixed positions and colon-free ids
  (`gateway/run.py:2773-2799`). Matrix ids (`!room:server`, `@u:server`) and the Slack `scope_id` slot break both.
- Lives in: `gateway/session.py:build_session_key`, `gateway/run.py:_parse_session_key`. Decoder consumers route
  real deliveries: `gateway/run_notifications.py:652` and `:1502` (process/delegation completions),
  `gateway/run_shutdown.py:1013` (shutdown notices), `gateway/run_auto_resume.py:29` (auto-resume routes).
- Property test: Hypothesis. Generate `SessionSource` (platform, chat_type, chat_id/user_id/thread_id/scope_id
  from alphabets that include `:`, `!`, `@`, `.`) and the two per-user flags. Assert decode(build(src))
  recovers (platform, chat_type, chat_id, thread_id). Assert build is injective over pairs that differ in the
  isolation-relevant fields.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed** (`GD-03`):
  `agent:main:matrix:group:!abc:example.org:@u:example.org -> chat_id '!abc'`;
  `agent:main:slack:group:T123:C456:U1 -> chat_id 'T123'` (the workspace id, not the channel);
  `agent:main:slack:dm:T123:D9:1700.1 -> chat_id 'T123', thread_id 'D9'`. Any completion, shutdown notice or
  auto-resume that falls back to the parsed key goes to a nonexistent chat for every Slack workspace with
  `team_id` set and every Matrix room. Collision on build is suspected only: a group `a` with participant `5`
  and a group `a` with thread `5` (shared) both give `...:group:a:5`. It needs a user id equal to a thread id.
- Design that removes it by construction: a frozen `RouteKey` dataclass persisted as a structure (or
  length-prefixed / percent-escaped components). Delivery reads the route record and never parses a key string.

## GD-04: Inbound dedupe lives in N per-adapter, in-memory caches
- Invariant: one platform message id produces at most one turn, through reconnects, adapter rebuilds, process
  restarts and redeliveries later than any TTL.
- Recurrence: ~75, 2026-03-22..2026-12-09. 43b8951beb a platform replay after a reconnect is no longer answered
  twice (rebuilt adapter had an empty cache); 3c5c389f18 widen the Slack Socket Mode TTL past 300s; b5f95d0890
  (relay) drop replayed inbounds that re-ran whole turns 2-5x; 22dfdc1c56 relay dedupe key per platform;
  45acd9beb5 ignore a redelivered /restart after the PTB offset ACK fails; 7a8ee8b29d Weixin dedupe by content
  fingerprint; 5e5ad634a1 Matrix duplicate messages; b9ec39939b Discord pre-seed dedup before awaiting;
  992f569fc1 Telegram admit replayed updates before PTB dispatch; cd9c79a20f a Slack redelivery after restart.
- Root cause pattern: each adapter has its own seen-set with its own type, size, TTL and durability:
  `MessageDeduplicator` (`gateway/platforms/helpers.py:30`), `set` (email `adapter.py:505`), deque+set (matrix
  `:685`), `OrderedDict` (whatsapp_cloud `:213`), dict + persisted receipts (telegram `update_admission.py`),
  dict (slack `:1066`, relay `gateway/relay/adapter.py:164`). The reconnect handover copies only attributes
  whose type is `MessageDeduplicator` (`helpers.py:87-90`).
- Lives in: `gateway/platforms/helpers.py:MessageDeduplicator`, `carry_inbound_dedup`, plus each adapter's own cache.
- Property test: Hypothesis `RuleBasedStateMachine` over one adapter: rules `deliver(id)`, `redeliver(id)`,
  `reconnect()` (rebuild + carry), `restart()` (new process, same HERMES_HOME), `advance(dt)` up to the
  platform's documented replay horizon, `burst(k)` (more than max_size ids). Invariant: turns started per id <= 1.
  Run it parametrized over every adapter class.
- Formal model candidate: yes. Vars: `seen` (per instance), `durable_seen`, `inflight[id]`, `turns[id]`,
  instance generation. Property: `turns[id] <= 1`.
- Counterexample in baseline: **confirmed** (`GD-04`). Build two `WhatsAppCloudAdapter`s, see `wamid.X` on the
  old one, then `carry_inbound_dedup(old, new)`. `new._dedup_wamid("wamid.X")` returns `True` (admitted again),
  because `_seen_wamids` is an `OrderedDict`, not a `MessageDeduplicator`. Matrix `_processed_events`, email
  `_seen_uids`, slack `_processed_message_ts` and relay `_seen_inbound` share the gap (by reading). Restarts drop
  every non-Telegram cache (suspected for Meta webhook retries after a crash mid-request).
- Design that removes it by construction: one durable inbound-admission table keyed by
  (platform, bot identity, message id), written before dispatch. Adapters stay stateless about dedupe.

## GD-05: Admission idempotency refuses a benign redelivery or edit as a conflict
- Invariant: a redelivered or edited message with a known id runs once as the original, or is handled as an
  edit. It is never answered with an error.
- Recurrence: 7, 2026-10-07..2026-11-11. 6483c39f84 editing a sent message no longer replies admission_conflict;
  fbaa6d8f87 an edited /queue or /steer mid-turn queues instead; eac24f9305 an edited idle /goal runs as its own
  turn; 55d86d3712 a re-fetched message with a local arrival time is not a conflict; cd9c79a20f a Slack redelivery
  after restart whose `channel_context` differed was refused; 3c2026869e an image retry re-staged under a new
  filename; 4dd26af18a an edited Telegram follow-up judged by its edit time.
- Root cause pattern: exactly-once is keyed on (principal, target, request id) plus a payload digest. The
  digest covers fields the adapter fills in locally at arrival (timestamp, re-fetched thread history, staged
  file names), so two deliveries of the same message hash differently.
- Lives in: `gateway/session_ingress.py:admit_message` (`ALREADY_ADMITTED_REPLY`, lines 42-80), `AuthorityRefusal('admission_conflict')`.
- Property test: Hypothesis. Generate a message, then a redelivery that changes only adapter-local fields
  (arrival time, context, staging path), or an edit. Assert the outcome is in {deduped, applied-as-edit}, never
  the conflict reply. Inverse: a real id reuse with different provider content is refused.
- Formal model candidate: no.
- Counterexample in baseline: **suspected**. Every adapter-local field that reaches the digest is a candidate.
  Not run: needs the native authority store.
- Design that removes it by construction: digest only provider-supplied immutable fields. Store adapter-derived
  context beside the admission, not in its identity.

## GD-06: Ambiguous outbound writes (timeout after the request left) produce double or lost finals
- Invariant: after a turn, the chat shows the final answer exactly once. When a write's fate is unknowable,
  any extra copy is marked as a possible duplicate, and no part of the answer is missing without a later
  redelivery.
- Recurrence: ~46, 2026-04-04..2026-11-14. 85cefc7a5a prevent duplicate delivery on Telegram send timeout;
  5dea7e1ebc no-message-id platforms posted 155 PR comments; 30f4cc707c codex final delivered twice; 18773a878e a
  timed-out preview or fresh final is not shown twice; 16fdcfab50 a timed-out stream send is redelivered marked,
  never left silent; a8bf7e417a an unsure interim no longer marks a clean final; 84e3b8d1ac a raised fresh-final
  timeout is not re-delivered by editing; 4f15cf431e an ack-lost final after a tool call is not resent unlabelled;
  333080de1f a capped streamed final is delivered once, not twice; 6a1fc81e1a a flood-frozen reply is finished in
  place, not sent twice.
- Root cause pattern: the stream consumer tracks "what the user sees" as `_last_sent_text`, updated only on
  success. Sends treat a timeout as possibly landed (`_hold_ambiguous_first_send`,
  `stream_consumer_transport.py:582`), but edits do not. A failed edit sends a "tail" computed from a stale prefix.
- Lives in: `gateway/stream_consumer.py:GatewayStreamConsumer` and its mixins in
  `gateway/stream_consumer_transport.py:_edit_existing` (535-578) and `_on_edit_failure` (615+), plus
  `gateway/run_turn_persistence.py:_ledger_uncertain_streamed_final`.
- Property test: Hypothesis (`$T/gd/prop_stream.py`). A fake chat model holds messages by id. Generate delta
  lists, a max length in {60, 120, 4096}, and an outcome script per write in {ok, fail, timeout_landed,
  timeout_lost}. Model the gateway fallback: send the final when `final_content_delivered` is false. Assert:
  a clean run shows the final exactly; with every write landed, the final is visible; any duplicate implies
  `delivery_uncertain`; a certain delivery implies the final is visible.
- Formal model candidate: yes. Vars: `visible[msg]`, `believed[msg]`, `pending_write` with outcome
  {landed, lost, unknown}, `uncertain`, `final_claimed`. Property: `final_claimed ∧ ¬uncertain ⇒ visible = final`,
  and no unmarked duplicate.
- Counterexample in baseline: **confirmed** (Hypothesis shrink, deterministic, `GD-06`). Deltas
  `["alpha ", "alpha "]`, max 60, outcomes `[send ok, edit timeout_landed, edit fail]`. Chat shows
  `['alpha alpha ', 'alpha ']`, final `'alpha alpha '`, `delivery_uncertain=False`. The edit that timed out
  landed, the next edit failed, and the consumer re-sent the "unseen" tail. Result: an unmarked duplicate.
  Same output when the second error is `Timed out`, `message to edit not found` or `can't parse entities`.
- Design that removes it by construction: an outbound write log per turn, where each write is
  {ok, failed, unknown} and visible state is derived from the log. Any unknown write makes later sends
  "marked possible duplicate". One delivery state machine shared by stream, fallback and ledger.

## GD-07: Multi-message send that fails part-way re-sends the head or drops the tail
- Invariant: if a split send fails after k of n parts landed, the retry sends exactly parts k+1..n, and the
  result reports partial delivery.
- Recurrence: ~29, 2026-04-10..2026-12-07. c8cde58273 a split send that fails mid-way is never re-sent whole;
  595f3a289c split replies resume from the refused chunk, never re-send the head; 7efba7c85f never resend a
  standalone chunk after a lost reply; 33f3b4de74 a timed-out stream send Telegram split again finishes its unsent
  tail; 91af8f4b19, 33ce46aa5f continuation-chunk timeouts; a8e8663d9c (feishu) a refused chunk fails the whole
  send; 2ea8f43246 rich parts keep the retry when nothing landed; b4054a1a57 albums never resend after a lost
  reply; 0ab36ea137 a /stop during an overflow head send sends no more chunks.
- Root cause pattern: resumable partial delivery (`raw_response["partial_overflow"]`) is opt-in per adapter.
  `_send_with_retry` resends the whole payload whenever a result lacks that flag (`base.py:3479-3484`). The
  retryable-error classifier is substring matching (`base.py:1709-1711`: `"connectionreset"` does not match
  `"Connection reset by peer"`).
- Lives in: `gateway/platforms/base.py:_send_with_retry` (3466-3560), each adapter's chunk loop, e.g.
  `plugins/platforms/matrix/adapter.py:send` (1228-1250, `return SendResult(success=False, error=str(exc))` at 1245).
- Property test: Hypothesis, run over every adapter class with a stubbed transport. Generate a long text and a
  failure index k with an error class (network, reset, timeout, 4xx). Run `_send_with_retry`. Assert each chunk
  index is posted at most once (unless the write was marked uncertain), every chunk is posted or the result is
  failure, and `success=True` means the whole text is visible.
- Formal model candidate: yes, merged with GD-06's write log (parts as writes).
- Counterexample in baseline: **confirmed** (`GD-07`, real `MatrixAdapter`, transport stubbed so the 2nd
  `_send_room_message` raises). `OSError("network is unreachable")`: 3 messages, `word0` posted twice (the whole
  payload re-sent), `success=True`. `ConnectionResetError("Connection reset by peer")`: 2 messages, the second
  is "(Response formatting failed, plain text:)" re-sending from `word0`. `word2999` is never posted, yet
  `success=True` (duplicate head and lost tail, reported as success).
- Design that removes it by construction: the base class owns splitting and posts parts through a
  per-part primitive `send_one(part) -> {ok, failed, unknown}`. Resume always starts from the first non-ok
  part. Adapters cannot hand-roll loops.

## GD-08: Busy follow-ups are overwritten, merged across kinds, or dropped
- Invariant: every message accepted while a turn runs is processed later exactly once, in arrival order
  (or merged by an explicit, content-preserving rule). A message that is refused tells the sender.
- Recurrence: ~168 (broad), 2026-03-17..2026-12-10. ed1b34128b queued voice/video/document follow-ups keep their own
  FIFO turn (three voice notes collapsed into one, #114363); a577a59ab5 keep reply context when busy follow-ups
  merge; 467c1f492b debounced text never replaces a queued location; 428a3e0cf0 + 4d0cdd4f31 a follow-up past the
  queue cap gets a notice, not silence; 0fba8e4b5d a discarded lost turn never merges into the follower;
  98eb6ebdef rescued FIFO orphan runs exactly once, in order; cfb6f6e7b3 replay held inbound in arrival order;
  632a807a3e slash commands never interrupt a running agent; 680732c104 never interrupt with an internal completion.
- Root cause pattern: a single pending slot per session (`adapter._pending_messages[key]`) was later patched
  with a runner FIFO overflow list, a text debounce buffer and an STT queue. These are four stores with their
  own merge rules. The base merge function's fallthrough is assignment (`base.py:1704`).
- Lives in: `gateway/platforms/base.py:merge_pending_message_event` (1660-1704), `_queue_text_debounce` (3663+),
  `gateway/run_busy.py:_queue_or_replace_pending_event` (632-683), `_enqueue_fifo` (118).
- Property test: Hypothesis `RuleBasedStateMachine`. Rules: `inbound(kind ∈ {text, photo, voice, location,
  sticker, command, internal}, sender)` while busy, `turn_finishes()`, `stop()`, `reconnect()`. Model: an
  ordered list of accepted messages. Invariant: the sequence of processed inputs equals the model, with
  allowed merges only (photo burst, same-sender text debounce). No accepted message disappears, and a
  refusal produces a notice.
- Formal model candidate: yes. Vars: `slot`, `overflow`, `debounce`, `active`, `processed`. Property: no loss,
  FIFO order, and no message processed twice.
- Counterexample in baseline: **confirmed at function level** (`GD-08`): queue text "please also check the
  logs", then a LOCATION follow-up. The slot holds only the location (`'' LOCATION`), so the text is gone.
  The same holds for STICKER, COMMAND, and COMMAND→TEXT. The runner's busy handler routes non-photo
  follow-ups to the FIFO (`run_busy.py:663-683`), so in the full gateway this is reached only when the busy
  handler is absent or returns False. **Suspected** for that path (adapter-only use, handler exception at
  `base.py:3947-3951`).
- Design that removes it by construction: one durable per-session inbox (append-only, ordered). Merging is a
  pure function applied when the next turn is built, never at enqueue.

## GD-09: Stop/new generation fencing of in-flight output
- Invariant: after `/stop` or `/new` is accepted, no output of turns admitted before it reaches the chat, and
  no message admitted after it is swallowed.
- Recurrence: ~34, 2026-03-21..2026-12-05. 0ab36ea137 a /stop during an overflow head send sends no more chunks;
  4366dc8dc3 a /stop during the seal of a preview sends no overflow chunk; cc28398bad an accepted busy /stop drops
  held input before the route fence; a14caf7759 a stale post-/stop interrupt silently swallowed the next message;
  daaa56b755 fence pending-turn drain on run generation; 4725b95e11 refuse a cancel that races a queued steer;
  64df2faf12 avoid double-revoking slash confirms on busy /stop overlap; 3ec8773c4a the flood-aware finish stops
  after a reset; 30878411b8 a stale streamed finalize suppressed the complete response; 1044d9f25d /stop
  interrupted a sibling participant.
- Root cause pattern: cancellation is a flag (`interrupt_event`, `_run_still_current` callbacks) checked at
  chosen points, not a generation stamp carried by every outbound write. Each new send path needs its own check.
- Lives in: `gateway/stream_consumer.py` (`run_still_current`), `gateway/run_busy.py`,
  `gateway/run_turn_runner.py`, `gateway/platforms/base.py` (interrupt handling around 4337-4402).
- Property test: Hypothesis stateful. Interleave `admit(msg)`, `agent_emits(chunk)`, `stop()`/`new()`,
  `send_completes()`. Every outbound write carries the generation of its turn. Invariant: no write with a
  generation below the latest stop reaches the fake chat after the stop is acknowledged, and every message
  admitted after the stop is processed.
- Formal model candidate: yes. Vars: `gen`, `turn_gen[t]`, `outbox` of (gen, payload), `chat`. Property:
  `∀ w ∈ chat_after_stop: w.gen = gen`.
- Counterexample in baseline: **none found** (not run; needs a full runner harness).
- Design that removes it by construction: a monotonic route generation is checked at the single egress choke
  point (adapter `send`/`edit`), so stale-generation writes are dropped there.

## GD-10: Restart/shutdown: replayed control commands, restart loops, resume exactly-once
- Invariant: a turn in flight at shutdown is resumed or reported exactly once after restart. A control command
  (/restart, /update, /stop) is executed once even when the platform redelivers it, and no restart causes
  another.
- Recurrence: ~512 (broad). 45acd9beb5 ignore a redelivered /restart after the PTB offset ACK fails (a
  self-perpetuating restart loop); cdd553945e guard stale /restart redelivery when the marker is missing;
  89b7b4405f a timed-out /restart ack is not posted again; 1674c214b2 a restart loop longer than the notice history
  stays quiet; c9df4bc094 default restart_drain_timeout 0 to kill a systemd crash loop; 1136f135dd crash recovery
  never redelivers a suppressed reply; 557e61d226 replay the pending spool before boot resume turns; b6304321dd an
  exhausted turn whose user row was compacted away is not replayed; f5b16e1bd9 an interrupted automation turn is
  never told to resend; 41e29a601e clear resume_pending for all claimed rows before any redelivery.
- Root cause pattern: dedupe of side-effecting commands is special-cased by marker files. The /restart guard is
  Telegram-only and uses numeric update ids (`gateway/run_busy.py:1656-1721`, markers written at
  `gateway/slash_commands.py:686-694`). In-flight state is spread over spool files, ledger rows, notify markers
  and resume flags, each with its own replay order.
- Lives in: `gateway/run_busy.py:_is_stale_restart_redelivery`, `gateway/run_shutdown.py`,
  `gateway/run_startup.py`, `gateway/delivery_ledger.py:sweep_recoverable`, `gateway/restart_loop_guard.py`.
- Property test: Hypothesis stateful, with process lifetimes as rules: `inbound(cmd|msg, id)`,
  `crash()`/`graceful_stop()`, `boot()`, `platform_redeliver(unacked ids)`. Invariant: each id causes ≤1
  execution, and every turn in flight at stop ends in exactly one of {resumed, notified, delivered}.
- Formal model candidate: yes. Vars: `acked`, `executed[id]`, `inflight`, `markers`, process epoch. Property:
  `executed[id] ≤ 1`, and no infinite stop/boot cycle driven by a single message.
- Counterexample in baseline: **suspected**. The /restart redelivery guard returns False for every platform
  except Telegram (`run_busy.py:1667-1668`). A Slack Socket Mode replay of an unacked /restart after a restart
  (the redelivery class of 3c5c389f18 / cd9c79a20f) would restart again. Not run.
- Design that removes it by construction: control commands go through the same durable admission table as
  GD-04 (executed at most once per id). Shutdown writes one per-turn lifecycle record that boot folds.

## GD-11: Adapter replacement (reconnect) loses or double-owns instance state
- Invariant: at an adapter swap, every piece of per-chat state the old instance held (dedupe ids, held inbound,
  pending sends, flood windows, topic bindings, token lock, reconnect slot) is owned by exactly one live
  instance afterwards.
- Recurrence: ~107, 2026-03-22..2026-12-10. 43b8951beb (dedupe caches), 8c96f17457 (buffered batches), 7748c7f484
  (hold queue), f66b6cddb3 (attachments), 0b3ae2e2aa (DM topics), 4a8e116ccb (flood windows), 3f8294e6ea (reconnect
  slot), 2e2fd69687 (owed restart notice), 620ef5993f (token lock on cancelled disconnect), bd7938fa0c (watcher task).
- Root cause pattern: the adapter object is both connection and state store. Handover is a list of ad hoc copies
  (`helpers.py:carry_inbound_dedup` reflects over `vars()`, `hand_over_held_inbound`, per-adapter
  `adopt_held_inbound`), so each new piece of state needs a new copy.
- Lives in: `gateway/platforms/helpers.py:79-101`, `gateway/run_adapters.py`, `gateway/run_adapters_recovery.py`,
  `plugins/platforms/telegram/telegram_replacement.py`.
- Property test: Hypothesis stateful. Rules mutate adapter state (inbound held, sends pending, flood window set,
  topic bound), then `swap()` at random points, including mid-send and on a failed connect. Invariant: the
  multiset of state items over live instances is preserved, and no item has two owners.
- Formal model candidate: yes. Vars: `owner[item] ∈ {old, new, none}`, `connected[inst]`. Property: `owner ≠ none`
  for live items, and a single owner.
- Counterexample in baseline: **confirmed** for dedupe (see GD-04, `GD-04` line). Other state is suspected.
- Design that removes it by construction: per-chat state lives in a runner-owned store keyed by
  (platform, bot). Adapters are stateless connections that read it.

## GD-12: Rate-limit / Retry-After parsing and honoring
- Invariant: any server wait hint parses to a finite delay in [0, cap] without raising. A send refused for
  flood is retried once the penalty passes, never inside it, and never dropped.
- Recurrence: ~80, 2026-03-16..2026-12-07. 66f70a5a37 a 5,000-digit Retry-After made `int()` raise and killed the
  watcher; dfffd0ee1e cap inline waits (a 97-minute FloodWait froze inbound); a444b673ad, ae900cba9c, 678b0649ab,
  a0a3c716fc, 1b3c51bccc, 595f3a289c, 556fac2d2e, 8dd0db7599 (fail closed, marked redelivery after the penalty,
  edit storms, per-chat cooldown, 429 survival, cursor kept).
- Root cause pattern: at least 7 parsers/clamps (`agent/retry_utils.py:parse_retry_after_seconds`,
  `discord/standalone_rest.py:_seconds`, `discord/adapter.py:_extract_discord_retry_after`,
  `signal_rate_limit.py`, `slack/adapter.py:_retry_after_from_exc`, `delivery_ledger.py:flood_wait_seconds`,
  `status_report/transport.py:_retry_after_s`), each with different caps. Some callers sleep uncapped
  (`discord/adapter.py:4112-4120` typing loop).
- Lives in: the functions above, plus `gateway/platforms/base.py:_send_with_retry` (cap `_SEND_RETRY_INLINE_WAIT_CAP_SECS`).
- Property test: Hypothesis. `st.one_of(text(), floats(allow_nan=True, allow_infinity=True), integers(),
  dictionaries(...))` into every parser. Assert no exception and `0 ≤ r < cap` with r finite. Stateful part:
  a clock plus a flood window, checking no send falls inside the window and every refused send is eventually sent.
- Formal model candidate: no (the timing part is covered by GD-06's ledger model).
- Counterexample in baseline: **confirmed** (`GD-12`). `parse_retry_after_seconds("inf")`, `("1e400")` and
  `({"Retry-After": "Infinity"})` return `inf`. `parse_retry_after_seconds(10**400)` raises `OverflowError`.
  `_extract_discord_retry_after` passes `inf` through `max(1.0, ·)`, and the typing loop calls
  `asyncio.sleep(retry_after)` uncapped. Severity is low: the values come from the platform server.
- Design that removes it by construction: one `Wait.parse(raw) -> Wait | None` value type (finite, clamped)
  used by every adapter. One per-chat flood window owned by the egress layer.

## GD-13: One process per bot token (scoped token locks)
- Invariant: at any instant at most one live process holds the lock for a given (scope, token). A lock whose
  owner is dead is reclaimable. The holder never mistakes its own lock for a foreign one.
- Recurrence: ~25, 2026-03-14..2026-11-30. 3fc0cfb902 atomic stale-lock removal via tombstone rename (two racers
  both won); 2e18e29723 self-reacquire by PID alone (the gateway called itself the foreign squatter); 7af94f3fda a
  dead gateway in another PID namespace kept its lock forever; 342d2718f9 a live one in another namespace keeps it;
  438501a4c0 own-predecessor conflicts never count as foreign; 620ef5993f a cancelled disconnect still frees the
  lock; 6879a621b1 a live foreign lock exits 78 instead of retrying forever; e541f21ed8 unusable lock dir keeps
  the adapter retryable; 653d304290 detect stale locks via cmdline on macOS; 4bded44b6a release stale locks on --replace.
- Root cause pattern: a JSON PID file with O_EXCL plus heuristics for staleness (pid, start_time, cmdline,
  namespace, flock). Validity is judged by reading content that another process may be writing at that moment.
- Lives in: `gateway/status.py:acquire_scoped_lock` / `_acquire_scoped_lock_at` (1479-1543),
  `gateway/status_scoped_locks.py:_scoped_lock_record_is_stale`.
- Property test: Hypothesis stateful with real files and simulated processes. Rules: `start(p)` split into
  atomic steps (open O_EXCL, write, read, replace, unlink) scheduled in a generated interleaving, `kill(p)`,
  `pid_reuse()`. Invariant: |{p : p believes it holds}| ≤ 1 among live p.
- Formal model candidate: yes (classic). Vars: `file ∈ {absent, empty, record(p)}`, `pc[p]`, `alive[p]`,
  `holds[p]`. Property: `□(|{p: holds[p] ∧ alive[p]}| ≤ 1)`.
- Counterexample in baseline: **confirmed** (`GD-13`). Racer A has `os.open(O_CREAT|O_EXCL)` the lock but has
  not yet `json.dump`ed (inside `_write_json_excl`, `status.py:1044-1052`). Racer B runs
  `_acquire_scoped_lock_at`: `_read_json_file` returns None, the file exists, so it unlinks (`status.py:1518-1520`
  "previous process died between O_EXCL create and json.dump()"), then creates its own and returns `True`. A's
  dump succeeds on the unlinked inode, and it also returns True. Both serve the same bot token.
- Design that removes it by construction: an OS lock held on an open file description (`flock`/`fcntl` on a
  per-token file, released by the kernel at death). Never judge liveness from file content.

## GD-14: Authorization decided by duplicated gates that drift
- Invariant: for every (source, config) the adapter's early gate and the runner's gate reach the same
  allow/deny decision, and an allowlist entry admits exactly the principals whose canonical id equals it.
- Recurrence: ~137 (broad). 3e2d5b66bb allowlist admitted any user_id sharing an `@` localpart; c648ecdca5,
  5bb933eedf, 9ca11399c0, 122ad719b5, 77180acc2c, 3899266a46, f41ac07695, 89d32052ed, d13d92cc82 (early gate vs
  runner gate: event construction, multiplex group chats, JSON list strings, admitting bot, profiles, empty lists).
- Root cause pattern: more than 30 adapter files parse `*_ALLOWED_USERS` / `allow_from` themselves
  (`grep -l ALLOWED_USERS plugins/platforms`) besides the runner's `authz_mixin.py:_coerce_allow_set` /
  `_principal_matches_allowlist` (88-205). Identity aliasing (WhatsApp LID/JID, Nostr npub/hex) sits in the matcher.
- Lives in: `gateway/authz_mixin.py`, `plugins/platforms/telegram/adapter.py:_is_user_authorized_from_message` (826),
  `plugins/platforms/discord/adapter_*auth.py`, `plugins/platforms/slack/adapter.py`.
- Property test: Hypothesis differential. Generate config (lists, CSV strings, JSON list strings, `*`, empty,
  usernames, numeric ids, emails in mixed case) and sources (DM/group/thread, profile). Assert
  `adapter_gate(src, cfg) == runner_gate(src, cfg)`, `cfg` empty implies deny (unless explicitly open), and no
  entry admits a principal it does not canonically equal.
- Formal model candidate: no.
- Counterexample in baseline: **none found** (not run end to end. The pure matcher looked exact after 3e2d5b66bb).
- Design that removes it by construction: one `AccessPolicy.decide(principal, chat, profile)` built from parsed
  config at load. Adapters call it and never parse allowlists.

## GD-15: Thread/topic routing of every outbound side channel
- Invariant: every write caused by an inbound message (reply, stream preview, tool progress, typing/status,
  media, approval card, notices) targets that message's thread/topic, or the documented fallback, and never
  the chat root silently.
- Recurrence: ~79, 2026-03-17..2026-12-04. 2f09df5615 (Discord progress into auto-thread), 33833e232e (Slack media
  lane anchor), 467534b43e (typing/status thread), 290c71a707, 16d8e44f7a, 41545f7ec5 (typing/progress fallbacks),
  09abbb97ca (topic media landed in root), 3ec8773c4a, f66b6cddb3, 15d65da5a2.
- Root cause pattern: each send path rebuilds `metadata` (thread_id, reply_to, topic) from the event by
  itself (`_event_thread_metadata`, `_metadata_for_send`, adapter-specific `_resolve_thread_ts`).
- Lives in: `gateway/run_turn_persistence.py` (`_event_thread_metadata` callers), `gateway/stream_consumer.py:_metadata_for_send`,
  `gateway/run_turn_progress.py`, each adapter's thread resolution.
- Property test: Hypothesis stateful over the runner with a recording fake adapter. Generate inbound in
  (root, thread T, topic K), then a turn that streams, emits progress, attaches media and asks approval.
  Invariant: every recorded write's (chat, thread) equals the route of the inbound that caused it.
- Formal model candidate: no.
- Counterexample in baseline: **suspected** (not run; the breadth of sibling fixes suggests more paths remain).
- Design that removes it by construction: a `ReplyTarget` value resolved once at admission and passed to
  every egress call. Adapters accept a `ReplyTarget`, not loose metadata.

## GD-16: Out-of-turn gateway work reads the launch profile
- Invariant: work done outside a turn for a served profile (notices, redelivery, auth reads, teardown) touches
  only that profile's home, config and secrets.
- Recurrence: ~71, 2026-06-28..2026-12-09. 0536b2a147, 93030a84e9, 90a65d6e38, 7befc1d2dd, 651c5160b7, 538c419d2e,
  62be7043ff, 21260c3281, 195bf48ee5, 2e2fd69687 (profile-scoped notices, allowlist edits, teardown hooks, auth
  reads, /compress, liveness, topic state, keys, spools, reconnect notices).
- Root cause pattern: profile is ambient (env, module globals such as `gateway/run.py:1436 _hermes_home`,
  contextvars). Every thread or task hop must rebind it by hand.
- Lives in: `gateway/run_profile_scope.py`, `gateway/profile_routing.py`, boot/timer/watcher entry points.
- Property test: Hypothesis stateful, two profiles in one process, timers and redelivery interleaved. File
  opens are instrumented, and every touched path must lie under the owning profile's home.
- Formal model candidate: no.
- Counterexample in baseline: **none found** here. Likely covered by a profile slice.
- Design that removes it by construction: an explicit `ProfileContext` argument and no ambient home.

---

| class | recurrence (subject grep, ~) | test tool | counterexample |
|---|---|---|---|
| GD-01 message splitting | ~118 | Hypothesis | confirmed (fenced indentation stripped; chunk > max at small max) |
| GD-02 markup conversion | ~96 | Hypothesis differential vs spec parser | confirmed narrow (NUL placeholder collision); 60k examples clean otherwise |
| GD-03 session key encode/decode | ~40 | Hypothesis | confirmed (Matrix and Slack keys decode to wrong chat) |
| GD-04 inbound dedupe | ~75 | Hypothesis RuleBasedStateMachine | confirmed (WhatsApp Cloud id re-admitted after adapter rebuild) |
| GD-05 admission conflict on benign redelivery | 7 | Hypothesis | suspected |
| GD-06 ambiguous writes, double/lost final | ~46 | Hypothesis (fake chat) + TLA+ | confirmed (timed-out edit then failed edit gives unmarked duplicate) |
| GD-07 partial split-send failure | ~29 | Hypothesis | confirmed (Matrix: head re-sent; tail lost, reported success) |
| GD-08 busy follow-up loss/merge | ~168 | Hypothesis RuleBasedStateMachine + TLA+ | confirmed at function level (queued text overwritten by location) |
| GD-09 stop/new generation fencing | ~34 | Hypothesis RuleBasedStateMachine + TLA+ | none found (not run) |
| GD-10 restart/redelivery/resume | ~512 | Hypothesis RuleBasedStateMachine + TLA+ | suspected (/restart guard Telegram-only) |
| GD-11 adapter replacement handover | ~107 | Hypothesis RuleBasedStateMachine + TLA+ | confirmed for dedupe; rest suspected |
| GD-12 Retry-After / flood | ~80 | Hypothesis | confirmed (inf wait, OverflowError) |
| GD-13 token lock mutual exclusion | ~25 | Hypothesis interleavings + TLA+ | confirmed (two holders via empty-file unlink race) |
| GD-14 duplicated authorization gates | ~137 | Hypothesis differential | none found |
| GD-15 thread/topic routing of side channels | ~79 | Hypothesis RuleBasedStateMachine | suspected |
| GD-16 out-of-turn profile scope | ~71 | Hypothesis RuleBasedStateMachine | none found (other slice) |
