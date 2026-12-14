# Harness invariants, theme B: prompt and cache stability (items 13-17)

Auditor key: B-cache. Read-only audit of the rewrite at HEAD `fbc89073df` (`rewrite/first-principles`) against
main at `770108ef16` (`_refs/hermes-baseline`). Probes and the mutation copy are in
`_refs/tmp/harness-1213/B-cache/` (`probe_*.py`, `mut/`, `mrun.sh`). Nothing in the repo, a worktree or the
baseline was modified.

## One status per item (the worst sub-status)

| # | Status |
|---|---|
| 13 | holds-unproven |
| 14 | broken (14b voice/per-turn instructions in the system message; 14c `/model` keeps the old model's prompt and tools[]) |
| 15 | partial |
| 16 | broken (16a an oversized image kills every later turn) |
| 17 | partial (notice escape gaps in `@file`/skill/plugin/vision parts; `MEDIA:` in JSON delivered; masking untested) |

## Summary table

| # | Invariant | Status | Owner of the fix |
|---|---|---|---|
| 13 | Full instructions only on first use (the cached-prefix part) | holds-unproven | `hermes.tools.registry` |
| 14a | Prefix stable: system prompt + tools[] pinned, resume byte-for-byte, memory/skills frozen | holds-unproven (test blind to drift sources) | `hermes.agent` |
| 14b | Per-turn `instructions` (voice turns) written into the system message | broken | `hermes.agent.transcript` / `notices` |
| 14c | `/model` switch keeps the old model's prompt and tools[] (model-dependent sections, V4A `patch` schema); cwd/surface change: the model is never told | broken (model switch), missing (cwd/surface note) | `hermes.agent.session` + `notices` |
| 14d | Resumed Anthropic session loses the split system breakpoint | partial (risk) | `hermes.agent.session`, `hermes.store` |
| 14e | No cache-break record or divergence diagnosis (main has both; telemetry rule 2) | missing | `hermes.agent.metering`, `hermes.core.metrics` |
| 15 | Tool definitions stable when web search is involved | partial: holds by construction, untested; native search not built (openai-native on Codex always fails) | `hermes.tools.registry.surface`, `hermes.model.wire.responses` |
| 16a | Oversized screenshot poisons every later turn (no shrink-and-retry) | broken | `hermes.model.wire.retry_repair` + `hermes.agent.images` |
| 16b | Image replay frontier: live rows keep every picture, resume rewrites history from row 1 (same as main) | partial | `hermes.agent.images` |
| 17a | `<hermes-notice>` look-alikes in tool output and user text | partial: tool output and typed text escaped and proven; `@file` contents, skill bodies, plugin context, memory recall and vision descriptions reach the model raw | `hermes.agent.conversation` |
| 17b | `MEDIA:` lines quoted in replies (code/quote masking, JSON strings, provenance) | partial (regression vs main on JSON strings; masking unproven) | `hermes.gateway.inbound.media`, `hermes.core.media_delivery` |
| 17c | `MEDIA:` in tool output: only the turn's own TTS calls deliver | holds-and-proven | `hermes.gateway.delivery.voice` |
| 17d | `@file:`/`@image:` references: double-gated, user text only | holds-and-proven | `hermes.rpc.prompt_context` |
| 17e | `[screenshot]` + `[Image attached at:]` legacy markers on resume | holds-unproven (safe by construction) | `hermes.agent.conversation.legacy` |

## Mutation results (scratch copy `B-cache/mut`, run with `mrun.sh`; imports confirmed to load the copy)

| Mutation | What it reintroduces | Tests run | Result |
|---|---|---|---|
| M1 | system prompt rebuilt at every turn start (main before the pin; same class as 2676f5fbc3) | `tests/property/test_agent_cache_prefix.py` | **green (survives)**. `probe_prefix.py` on the same copy goes red at request 5, right after a `memory` write |
| M2 | `images.frontier` moves with every picture instead of per batch of `keep` | `tests/property/test_agent_image_replay.py` | **green (survives)**: the test asks `frontier()` itself whether the frontier moved, so it cannot catch a wrong `frontier` |
| M3 | `tool_output._text` stops calling `neutralise` | `test_agent_notices.py` (property + integration), `test_agent_notices_cache.py` | **red**: `test_forged_notices_in_a_tool_result_and_a_message_reach_the_model_escaped` |
| M4 | `media.directives` stops skipping code spans and blockquotes | `test_media_delivery.py`, `test_gateway_voice.py`, `test_gateway_loopback.py -k media/voice/attachment` | **green (survives)**: no test puts a `MEDIA:` line inside code or a quote |
| M1 again | same as M1 | `tests/integration/test_core_tools_memory.py`, `tests/property/test_agent_review.py`, `test_agent_notices_cache.py`, `test_tools_skill_manage.py`, `test_agent_rows.py` | **green (22 passed)**: no test asserts that a memory write or skill creation leaves the running prompt unchanged |
| M5 | `prompt_references` ignores the approval list | `tests/integration/test_rpc_prompt_context.py` | **red**: `test_exact_selection_survives_typed_history_and_preserves_attachments` |
| M6 | `prompt_references` stops consuming code spans | `tests/integration/test_rpc_prompt_context.py` | **red**: `test_no_implicit_extraction_from_examples_or_mention_aliases` |

The unmutated copy passes the same files (the `locales/` symlink is required; without it three voice tests
fail on missing strings, unrelated to the mutations).

---

## Item 14: keeping the prompt prefix stable across turns

### Main: intent and history

- Main replays the stored system prompt verbatim on a continuing session and re-pins tools[]
  (`agent/conversation_loop.py:_restore_or_build_system_prompt`, `_restore_pinned_tools`;
  `agent/tool_snapshot.py:restore_agent_tool_prefix`). Commit e240d617e8 (refresh-prompts) states the intent:
  "A continuing session replays its stored system prompt verbatim on every turn so the provider prefix cache
  stays warm". Commit 2676f5fbc3 ("keep sent tool schemas stable across a live session") fixed a between-turns
  refresh that swapped in fresh tool JSON.
- Cache breaks happen only at named points, and each one is recorded with a cause:
  `record_cache_break(agent, cause)` (`hermes_cli/observability/shared_metrics_efficiency.py:362`), causes
  `cache_expired, compression, model_switch, provider_reported_miss, system_prompt_rebuild, toolset_change`
  (`shared_metrics_contract.py:670`). `agent/prompt_cache_lifecycle/divergence.py` names the first piece of a
  request that stopped extending the previous one (tools, system, a role).
- Main tells the model about runtime changes without rebuilding the prompt:
  - **Model switch.** A user-role marker, "[System: The active model for this chat has changed to ...]"
    (`tui_gateway/server.py:1140-1200`). It is a user row because strict providers reject a second system
    message (61622bb56a, #48338). Older markers are deduplicated (f09c56c003, cc04825c5d). That dedup deletes
    an earlier row, which is itself a small history rewrite: main's bug.
  - **Surface switch** (desktop to TUI). The note rides on the turn's user message and the prompt bytes are
    kept (`agent/surface_switch.py:1-10`, #104414: rebuilding "came back at a 1% cache hit").
  - **cwd or device change on resume.** Main rebuilds on purpose (`_stored_prompt_matches_runtime`), paying
    one break.
- The voice-turn guidance is a per-call prefix on the user message, never the system prompt
  (`hermes_cli/cli_chat_turn_mixin.py:463-465`).
- The gateway "Current Session Context" block is designed to be cache-safe: it never pins a per-turn sender
  name; sender names are prefixed on user messages instead (`gateway/session.py:393-440`). Live voice state
  goes on the user message (`gateway/session.py:366`).

### Rewrite at HEAD

- **Pinned at open.** `Session.open` pins the prompt and tools[] (`src/hermes/agent/session.py:1-6, 255-266`).
  `ToolSurface` is never rebuilt outside compaction (`src/hermes/tools/registry/surface.py:1-16`; the only
  reassignments are `turn.py:317,410` and `session.py:538`, all compaction). Resume restores
  `stored.system_prompt` and the stored tools document byte for byte (`session.py:308-324`).
- **Prompt tiers.** The prompt is built in three tiers (`src/hermes/agent/prompt/build.py:1-10,74-100`). The
  session block is date-only (`prompt/tail.py:116-129`).
- **Probe `probe_prefix.py`** (real Session, fake provider; a `memory` write, a `skill_manage` create, a
  `todo`, an image turn, then resume). All 6 requests kept identical tools[], an identical system message,
  and history that extends the previous request. The memory fact and the new skill stay out of the prompt for
  the rest of the session, which matches main's frozen snapshot.
- **Test.** `tests/property/test_agent_cache_prefix.py::test_every_request_extends_the_previous_one` and
  `::test_a_compaction_is_the_only_rewrite_and_keeps_the_prompt_bytes`, plus the TLA+ model
  `formal/cache_prefix`.
  - **But mutation M1 survives.** The generated tool calls (`CALLS`: terminal, read_file, search_files,
    todo_list, an unknown tool) never touch anything the prompt reads, so a harness that rebuilt the prompt
    every turn would pass.
  - **Overclaim.** M1 also survives the 22 tests of `test_core_tools_memory.py`, `test_agent_review.py`,
    `test_agent_notices_cache.py`, `test_tools_skill_manage.py` and `test_agent_rows.py`. The test column of
    `formal/INVARIANTS.md:32` names a "Hypothesis state machine (MCP connect, list_changed, check_fn flip,
    rename, memory write, skill install, restart, compression)", but the only state machine
    (`test_tools_mcp_surface_pin.py`) has no memory-write or skill-install rule. The memory and skill cases
    are covered in the TLA+ model only, as the same row's "(model only)" admits.
  - **Message comparison.** Messages are compared as parsed dicts, not bytes, so a key-order change in the
    request body would also pass.

**14a status: holds-unproven.**

**14b: per-turn `instructions` go into the system message: broken.**
- **Mechanism.** `Transcript.wire` appends `instructions` (and the overlay: host context plus personality)
  to the system message, ahead of all history (`src/hermes/agent/transcript.py:230-237`). The REPL sends voice
  turns with `instructions="Voice input. Respond conversationally ..."` (`src/hermes/cli/repl/app.py:567`).
  Desktop voice delegation, the API server and gateway API sessions pass per-turn `instructions` the same way
  (`rpc/live/sessions.py:339`, `gateway/api/sessions.py:401,427`).
- **Probe `probe_instructions.py`** (typed turn, voice turn, typed turn):
  `req 2: system_same=False history_extends=False`, `req 3: system_same=False history_extends=False`.
  Each switch between voice and typed input re-prefills the whole conversation.
  - On chat-completions routes (automatic prefix caching) that is everything.
  - On Anthropic the split head (14d) survives only in a live session.
- `set_personality` takes the same path (`session.py:568-582`). It is user-initiated, but it is neither
  recorded nor listed among `formal/cache_prefix`'s documented resets.
- Main is not perfect here either. Its voice prefix is call-local (not stored), so the next turn sends that
  user row without the prefix: one rewrite at that row on every voice turn. The rewrite's version is worse,
  because the system message sits ahead of the whole history. Both point to the same fix: store the
  guidance in the row's `api_content`.

**14c: model, cwd or surface changed. The model switch is broken; the cwd/surface note is missing.**

Model-dependent output is pinned at open and never refreshed:
- `prompt/guidance.py:66-82`: tool-use enforcement and execution guidance are gated on model-name lists
  (`texts.py:126-127`); Gemini/Gemma lines.
- `prompt/identity.py:66-74`: Alibaba model identity.
- The `Model:`/`Provider:` trailer (`prompt/tail.py:127`).
- In tools[]: `tools/specs/file.py:16-34` adds the V4A `patch` parameter only for OpenAI-family mains, and
  the surface is rendered with the route's model, provider and context length.

So a switch from Claude to GPT keeps Claude's prompt and the replace-only `patch` schema, and the reverse
keeps V4A. Main treats `/model` as a documented reset (`formal/cache_prefix/README.md` table; main records
`model_switch`, `shared_metrics_efficiency.py:375-392`) and also adds the user-role marker.

Evidence:
- **Probe `probe_switch.py`.** The resume runs on `other-model`; request 2 carries `"model": "other-model"`
  while the system prompt still says `Model: fake-model`, and nothing in the request says otherwise. The
  production path re-resumes the same way:
  - `rpc/live/engine.py:386-411` re-opens the session when `row.model`/`row.provider` changes and passes no
    note.
  - The stored prompt (with the old `Model:`/`Provider:` trailer, `prompt/tail.py:127`) is restored
    unchanged.
- **Probe `probe_cwd.py`.** Resumed in `elsewhere/`, the prompt still says `Current working directory: .../work`
  with no note, while tools run in `elsewhere/`.
- **Grep.** There is no surface-switch note and no model-switch marker anywhere in `src/hermes` (Python,
  JSON, TOML), `DECISIONS.md`, `decisions.tsv` or `PARITY.md`. The rewrite keeps the bytes (good) but drops
  main's correction channel, so the model reports and acts on stale identity, cwd and surface guidance.
- **Gateway session context.** `SessionOptions.context` (`session.py:144-147`) is the seam for main's
  "Current Session Context" block. No producer fills it:
  - every `SessionOptions(...)` in gateway, rpc and engine code omits `context`;
  - the only `context=` hit, `cron/host.py:122`, is the cron prompt's `Parts.context`, not this field;
  - `Session.set_context` has no caller.

  The per-platform `channel_prompts` config key is defined (`core/config/table.py:1030,1057,1081,1095`) but
  read nowhere outside the config views and key list. A user's channel prompts are silently ignored, which
  breaks the graceful-degradation rule for an in-scope feature. That is a parity gap rather than a cache
  bug; when it is built, it must follow main's cache-safe rules (no per-turn sender names in the block).

**14d: resumed Anthropic session: partial (risk).** `_system_prefix` is set only by `open`; a resumed session
has none (`session.py:191`). Probe `probe_anthropic_resume.py` (Messages wire, fake provider):
- requests 1-2, live: `system = [text 5084 chars + cache_control, text 5666 chars + cache_control]`;
- request 3, after resume: `system = [text 10750 chars + cache_control]`.

The text is identical, but the blocks are merged and the stable-head breakpoint is gone for the rest of the
session. Whether Anthropic treats the merge as the same prefix is not verified against the real API. Main's
divergence normaliser treats wrapping and unwrapping a single part as equal, not split against merged. Either
way, a resumed session loses the separate head breakpoint, which is exactly what protects it against 14b.

**14e: cache-break accounting: missing.** No `cache_break` metric, cause or divergence check exists in
`src/hermes` (grep, all file types). SPEC §6.2 says telemetry must match main. Main's `CACHE_BREAK_METRIC`
has no counterpart, and without a divergence check the cache is not observable in production.

### Fix design (item 14)

1. **One owner for "what Hermes says mid-conversation".**
   - Move per-turn `instructions` out of the system message into a typed part on the turn's user row:
     `Notice(Kind.TURN_GUIDANCE)` with `Placement.MODEL_COPY` and `Delivery.WITH_MESSAGE`, stored in the
     row's `api_content` like `Kind.MEMORY`.
   - It then lands after the cached prefix and is replayed byte-stable. The overlay keeps only text that is
     fixed for the session; a personality change becomes an explicit, recorded reset or a model-copy notice.
   - Owner: `hermes.agent.notices` + `hermes.agent.transcript`.
2. **`RuntimeDelta`, a typed value computed at resume and on every route change.**
   - Fields: `model`, `provider`, `platform`, `cwd`, `device`, each `Changed(old, new) | Same`.
   - **A model or provider change is a documented reset.** Rebuild the snapshot and the surface (both are
     model-dependent), re-pin and persist them, record `CacheBreak(MODEL_SWITCH)`, and add the one marker
     row (main's #48338 user-role form) so the model knows. Keeping the old bytes saves nothing, because the
     provider cache is per model anyway.
   - **Platform, cwd or device changes** keep the bytes and use the notice below.
   - Compute it from the persisted `PromptSnapshot.meta` against the live route and cwd. `meta` already holds
     model, provider, platform and cwd (`prompt/types.py:66-74`, `build.py:108-113`) but is not persisted;
     store it beside `system_prompt_hash`, typed, not re-parsed from prompt text.
   - Deliver a non-empty delta as one `Notice(Kind.RUNTIME_CHANGED)` on the next user row's model copy:
     never a system message, never a prompt rebuild, never deleting an older note.
   - The prompt converges at the next compaction. Owner: `hermes.agent.session`.
3. **Persist the stable-tier length** (or the snapshot's `sections`) so resume restores `system_prefix`.
   Owner: `hermes.agent.session` + `hermes.store.sessions`.
4. **`CacheBreak` (cause enum as main's) and a prefix-divergence check.** Emit it from the one place a
   request is built (`Turn.chat`), comparing piece digests of the last answered request. Map it to main's
   metric. Owner: `hermes.agent.metering`, `hermes.core.metrics`.
5. **Test.** Extend `test_agent_cache_prefix` with the drift sources: `memory`, `skill_manage` create, an
   image turn, a voice turn (`instructions`), a resume on another model/cwd/platform, and an Anthropic-wire
   variant. Compare raw request bytes. Then rerun M1; it must go red.

---

## Item 13: full instructions only on first use (cached-prefix aspect only; the token-budget side is theme A)

- **Main.** Deferred tools sit behind `tool_search`/`tool_describe`/`tool_call`; skills are an index in the
  prompt, and `skill_view` returns the body as a tool result.
- **Rewrite.**
  - The same bridge is built once into the pinned surface (`surface.py:1-16`); late tools stay reachable
    through the bridge without touching tools[] (`surface.py:13-16`).
  - Guidance sections that depend on tool names are computed from the pinned names at build
    (`prompt/build.py:80-84`, `PromptInputs.tool_names`).
  - First use of a deferred tool or a skill adds only a tool result; nothing re-renders tools[] or the prompt.
- **Tests.**
  - `test_agent_cache_prefix` generates calls to deferred tools by name and asserts tools[] bytes hold.
  - `tests/property/test_tools_mcp_surface_pin.py` (state machine) holds tools[] across MCP
    `list_changed`, a late connect, reload and resume.
- **Not mutation-checked here.**

**Status: holds-unproven** for the prefix part. Fix: none needed beyond adding a first-use `skill_view` and
`tool_describe` to the extended prefix test.

---

## Item 15: tool definitions stable when web search kicks in

- **Main.**
  - On xAI Responses, main swaps the client `web_search` 1:1 for Grok's native `{"type": "web_search"}`,
    appended at the end, when the search backend resolves to xai (or when resolution fails, fail-closed to
    native). Otherwise it renames the client tool to `hermes_web_search` (`agent/transports/codex.py:168-300`,
    #48108).
  - On the Codex backend with `web.search_backend: openai-native`, it makes the same swap.
  - The decision reads config on every request (`get_active_search_provider()`), so a backend change or a
    transient resolution error mid-session flips tools[] between native and alias: main's implementation
    bug. The intent is a deterministic 1:1 swap, never an additive grant.
- **Rewrite.**
  - `wire_tools` aliases reserved names as a pure function of the route
    (`src/hermes/model/wire/responses.py:286-331`); xAI always gets `hermes_web_search`.
  - Replayed `function_call` names are mapped with the same alias table (`responses.py:123-124`), so history
    and tools[] agree.
  - No provider-native web search is declared on any route, so tools[] cannot change when search runs.
    xAI search is client-side through the `xai` vendor (`tools/web/xai.py`).
  - `openai-native` is a vendor whose search always fails with "requires the Codex Responses transport"
    (`tools/web/vendors.py:35,416`), even on the Codex route. Main delivered native search there.
  - No test covers `_reserved`/`_alias`: `grep -rlE 'hermes_tool_search|hermes_web_search|ALIAS_PREFIX|wire_tools|_reserved\(' tests contracts`
    finds nothing, and no contract fixture holds an xAI Responses wire body.
  - No decision row mentions `openai-native` (`DECISIONS.md`, `decisions.tsv`, `PARITY.md`).

**Status: partial.** Stability holds by construction but is unproven, and the native search capability is
missing (openai-native on Codex is broken relative to main).

**Fix design.**
- Decide hosted tools once, when the surface is built: `ToolSurface.hosted: tuple[HostedTool, ...]`, with
  `HostedTool` an enum (`WEB_SEARCH`, ...).
- The surface records which client tool it replaced; wire builders render it per api mode (Responses
  `{"type": "web_search"}` in the replaced tool's slot, not appended), and the reverse map comes from the
  surface.
- A config change takes effect next session or at compaction, as for every other surface change.
- Owner: `hermes.tools.registry.surface` (decision) + `hermes.model.wire.responses` (rendering).
- Test: a property test that tools[] bytes for xAI, Codex and OpenCode routes are identical across
  turns and resume, and that native mode swaps 1:1.

---

## Item 16: a screenshot must not invalidate the whole session

### 16a: oversized image: broken

- **Main.** `agent/turn_recovery.py:691-701`: on `image_too_large`, shrink data-URL image parts (4 MB target,
  or the max dimension parsed from the error, 8000 px default) and retry once
  (`agent/conversation_compression_image_shrink.py:122-170`). It is reactive on purpose
  (`agent/image_routing.py:471-474`: provider ceilings evolve). The shrink is copy-on-write on the per-call
  messages, so every later request sends the full image again, is rejected again, and shrinks again: main's
  implementation cost. The intent recovered: an oversized image must never end the conversation.
- **Rewrite.** `image_too_large` is classified (`model/errors.toml:116`) and its ladder is
  `(REPAIR, FALLBACK)` (`model/errors.py:94`), but `FIXES` has no entry for it
  (`model/wire/retry_repair.py:290-299`). `repair()` returns None, there is no fallback, and the call gives up.
  `images.load` sends full size on purpose (`agent/images.py:176-180`: "a provider's refusal is answered by
  shrinking, not ahead of it"), but nothing shrinks.
- **Probe `probe_bigimage2.py`** (fake provider answers the first request with 400 "image exceeds 5 MB
  maximum", then "ok"):
  - turn 1 is exactly one request, with no shrink or retry: `model_error | image_too_large`, with notice
    "retrying won't help. Pick another model";
  - turn 2 ("never mind, say hi") sends request 2 with `image parts=1`, the same rejected picture.

  Against a real provider that payload is refused the same way (`probe_bigimage.py` scripts the second
  refusal and turn 2 ends `model_error | image_too_large`). Every later turn resends the picture, so the
  conversation stays dead until a compaction or `/undo`.
- **Test:** none (`grep image_too_large tests`: no match).

**Fix design.**
- Add `FIXES[Reason.image_too_large] = _shrink_images` in `retry_repair`. It is pure: re-encode the request
  copy's data-URL parts to the limit parsed from the error.
- Make it stick. `Images` already keeps per-session route verdicts (`_refused`, `images.py:264-296`); add a
  typed `ImageLimit(max_bytes, max_side)` learned from the refusal.
- The kept picture gets a derived, content-addressed variant
  (`native-inputs/<sha>/<name>@<side>.png`, made once, deterministic), and the row's `Image` part points at
  it.
- Later requests then send the shrunk bytes: one rewrite at the rejected request (which was never cached),
  then stable.
- Owner: `hermes.model.wire.retry_repair` (immediate retry) + `hermes.agent.images` (durable choice).
- Test: an integration test like the probe asserting turn 1 answers after one retry and turn 2 sends the
  shrunk bytes, plus the replay property that the shrunk variant is what resumes.

### 16b: replay frontier: partial

- **Rewrite design** (`agent/images.py:1-15, 369-463`):
  - Live rows keep their pictures as data.
  - Stored rows keep `[screenshot]` text and get pictures back only at or past a frontier that moves in
    whole batches of `keep` (`frontier`, `images.py:429-432`, main's batched frontier).
  - Tool-result pictures go as text after resume ("only user rows are replayed", `images.py:12-14`).
  - The per-row choice of picture vs text for tool results is fixed when the row is written
    (`images.py:279-289`), so a later route never rewrites an earlier request. That part is right.
- **Probe `probe_images_resume.py`** (6 single-image turns, then resume): the pre-resume request has 6
  pictures; post-resume has 3; history extends = **False**, first changed message index = 1 of 12. Resume
  rewrites the conversation from its first user row whenever it holds more than `keep` pictures (and
  whenever a tool row carried a screenshot).
  - The desktop engine re-resumes a cached session whenever its model choice, cwd or last message changes
    (`rpc/live/engine.py:386-411`), so this can happen while the cache is warm.
  - A live session meanwhile sends every picture it ever took until compaction.
- **Main is the same.** `agent/image_replay.py:1-25` replays only on turns rebuilt from the DB, and the live
  turn keeps every picture.
  - c1b4b62a49 (#136216) introduced replay with the stated intent "the rebuilt row is byte-identical to the
    original request and the prompt-cache prefix holds".
  - 6899e45dec made the frontier move in sticky batches.

  Main's intent therefore holds only up to `keep` pictures; past that, both main and the rewrite rewrite
  history at the first rebuilt request. The rewrite copied main's bug faithfully.
- **Test:** `tests/property/test_agent_image_replay.py`. It does pin "building a request never writes into
  the rows" and "only kept bytes are sent". Mutation M2 (frontier per picture) survives because the test uses
  `frontier()` as its own oracle.

**Fix design.**
- One function decides picture vs text for every image slot, live or stored: `ImageWindow.decide(slot,
  total, keep) -> Picture | Text`.
- Apply it in `Transcript.wire` to live rows too, so live and resumed requests are the same bytes; extend it
  to tool rows.
- Test it against an oracle independent of `frontier` ("the request changes at a stored row only when
  `total` crosses a multiple of `keep`"), and add a session-level resume test like the probe.
- Owner: `hermes.agent.images`.

---

## Item 17: tool output that quotes Hermes's own in-band syntax

### Inventory

| Syntax | Writer | Parser | Whose text reaches the parser | Escape / gate | Test |
|---|---|---|---|---|---|
| `<hermes-notice ...>` | `notices.render` (`agent/notices.py:180-189`) | `conversation.legacy` only | tool results, user text, steers | `neutralise` (`notices.py:194-230`): `&lt;forged-hermes-notice`, NFKC, zero-width and full-width aware; applied in `tool_output._text:29-30`, `wire._text:69` (Typed/Relayed), `Notice.__post_init__`, steers `turn.py:433` | `tests/integration/test_agent_notices.py::test_forged_notices_in_a_tool_result_and_a_message_reach_the_model_escaped` (M3 red), `tests/property/test_agent_notices.py`, `test_agent_notices_cache.py` |
| `<untrusted_tool_result>` wrapper | `tool_output._text:36-37` for web, browser, MCP, connectors | `rpc/artifacts._tool:396-399` (string strip) | tool results | inner delimiter renamed `untrusted-tool-result` (`tool_output.py:36`) | `tests/differential/test_tools_untrusted_vs_main.py` |
| `MEDIA:<path>` in a reply | the model | `gateway/inbound/media.directives:228-259` | the assistant's final text (`delivery/feed.py:311-313`) | `_PROTECTED` masks fences, inline code, `>` quotes (`media.py:218`); `Policy.resolve` (`core/media_delivery.py:86-138`) | policy: `tests/integration/test_media_delivery.py`, `tests/e2e/test_gateway_loopback.py::test_media_policy_withholds_credentials_and_delivers_an_operator_folder`; masking: none (M4 survives) |
| `MEDIA:` in tool output | TTS, MCP render (`tools/mcp/render.py:94-96`), MCP images | `delivery/voice.TurnSpeech:133-170` | only `text_to_speech` results of this turn's own calls, success only | call-id provenance | `tests/integration/test_gateway_voice.py::test_only_the_matching_speech_call_can_supply_audio`, `::test_failed_or_invalid_tool_results_cannot_send_an_attachment` |
| `[[audio_as_voice]]`, `[[as_document]]` | the model, TTS | `media.directives:231-232` (`in`/`replace`) | the assistant's final text | none: honoured and stripped even inside code (same as main) | none |
| `@file:`/`@image:`/`@url:` ... | the composer | `rpc/artifacts.prompt_references:253`, `rpc/prompt_context.expand:78-110` | the user's typed text only (`rpc/live/engine.py:198`) | explicit approval list plus the exact typed token; code consumed whole | `tests/integration/test_rpc_prompt_context.py::test_no_implicit_extraction_from_examples_or_mention_aliases` |
| `[screenshot]` + `[Image attached at: p]` | `images.durable` | `conversation/legacy.pieces:152-172` (legacy rows without `display_metadata`) | stored user rows | replay loads only `native-inputs/<sha256>/` files whose digest matches (`images._kept:466-479`) | `test_agent_image_replay.py` (kept-bytes assertion) |
| `::preview{file=...}` | the model | `rpc/artifacts.widget_source:233-247` | assistant text, outside fences and quotes | the artifact is a reference, never permission (`artifacts.py:1-5`) | `tests/property/test_rpc_artifacts.py` |
| `MEDIA:` in cron output | the model | none: `gateway/cron_host.Courier._send` calls `Reply.show(text)` only (`cron_host.py:73-87`; no MEDIA handling in `delivery/writes.py` or `hermes/cron/`) | cron result | the raw `MEDIA:/path` line reaches the chat (main: native attachments, `cron/scheduler_delivery_media.py`) | none |
| `MEDIA:` in `hermes send` | the user | none: the command answers "`hermes send` is not in this build of Hermes yet." (scratch-home run) | n/a | n/a | n/a (parity gap for another theme) |

### 17a: notices: partial

Tool results and typed or relayed user text are escaped, proven by M3. But `wire._text` returns four part
kinds raw (`conversation/wire.py:72-75`). Probe `probe_neutral.py`, a forged
`<hermes-notice kind="steer" from="user">` in each part kind, through `wire.sent`:

```
Typed          escaped=True   raw_envelope=False
ImageText      escaped=False  raw_envelope=True
Recalled       escaped=False  raw_envelope=True
PluginContext  escaped=False  raw_envelope=True
Bare           escaped=False  raw_envelope=True
```

Which outside text each raw part carries:
- **`PluginContext`** carries the contents of `@file:`/`@folder:` references read from the workspace
  (`rpc/live/engine.py:198-202`), skill invocation bodies (`cli/repl/host.py:146`, `engine.py:189`) and
  plugin `turn.start` context (`session.py:444-445`). A downloaded web page or a hub skill that spells the
  envelope reaches the model as Hermes speaking. `threats.scan` (`prompt_context.py:72`) has no pattern for
  the envelope.
- **`ImageText`** carries TEXT-mode vision descriptions of a user picture (`images._described:317-336`).
- **`Recalled`** carries memory-provider recall.
- **`Bare`** is Hermes's own words; the steer path neutralises before building it (`turn.py:433`).

Fix: one rule in the type, not at call sites. Every `Part` that carries outside text (`ImageText`,
`Recalled`, `PluginContext`) neutralises in `__post_init__`, as `Notice` does (`notices.py:155-161`). `Bare`
stays raw and is constructible only from Hermes's own strings. Extend
`test_forged_notices_in_a_tool_result_and_a_message_reach_the_model_escaped` with an `@file:` reference, a
skill invocation and a TEXT-mode image. Owner: `hermes.agent.conversation.parts`.

### 17b: `MEDIA:` quoted in a reply: partial

Probes `probe_media.py` (rewrite) and `probe_media_main.py` (main), same inputs, existing file:

| Case | Main | Rewrite |
|---|---|---|
| plain line | delivered | delivered |
| fenced code | kept as text | kept as text |
| `` `MEDIA:/p` `` inline | delivered (main treats a backticked tag as live) | kept as text |
| `> MEDIA:/p` | kept | kept |
| JSON string `{"note": "MEDIA:/p"}` | **kept** (`_mask_json_string_media`) | **delivered, and the text is mangled to `{"note": }`** |
| indented code block | delivered | delivered |
| HTML comment | delivered | delivered |
| `"MEDIA:/p"` quoted in prose | delivered | delivered |
| inside an `<untrusted_tool_result>` echo | delivered | delivered |

- **JSON strings.** A regression against main. Main 3ccf4fdc6d (#35695) added code and blockquote masking;
  e8827ef704 (#34375) added `_mask_json_string_media` because "serialized tool results frequently embed a
  prior reply's text ... and re-delivered stale files". A model that echoes a tool's JSON (a web page, a log)
  attaches the file and corrupts the reply.
- **Default policy.** Both trees default to non-strict: any existing regular file outside the
  credential/system denylist is sent (`core/media_delivery.py:138`; main `gateway/platforms/base.py:1023-1067`).
  So a web page that says `MEDIA:/home/u/Documents/passport.pdf`, echoed by a misled model in prose, sends
  that file to the chat. The `untrusted_tool_result` warning is the only barrier.
- **Masking is untested.** No test exercises the `_PROTECTED` masking (M4).
- **Parity gaps, not item-17 bugs.**
  - Main also delivers bare local paths (`extract_local_files`, `base.py:3188-3218`), markdown image URLs
    (`extract_images`) and auto-appended `image_generate`/`video_generate` outputs
    (`gateway/run_media_append.py:20-24`). The rewrite has none of them (only TTS auto-append).
  - Cron output sends `MEDIA:` lines as literal text (main sends them as attachments,
    `cron/scheduler_delivery_media.py`).

**Fix design.** Make an attachment a typed value with provenance instead of a string the reply happens to
contain.
1. Parse the reply once into a `ReplyDocument` with a real Markdown parser (markdown-it-py, already the
   ecosystem choice; never regex for fences). `MEDIA:` is recognised only in paragraph text. Code (fenced and
   indented), quotes, HTML and JSON-looking spans are never directives.
2. Each candidate becomes an `Attachment(path, kind, provenance)`, where `provenance` is one of:
   - `ProducedThisSession`: a file-writing or producer tool's typed result named it;
   - `HermesCache`;
   - `OperatorRoot`;
   - `UserAttached`;
   - `Unproven`.
3. The delivery policy takes the provenance: `Unproven` is held back with the plain "attachment could not be
   shared" line unless the profile opts out (non-strict). Strict mode stays as an extra gate.
4. Cron and every other courier use the same `ReplyDocument` path (one owner).

Owners: `hermes.gateway.inbound.media` (parse), `hermes.core.media_delivery` (policy),
`hermes.agent`/`hermes.tools` (recording produced paths). Tests: a property test over generated Markdown
with `MEDIA:` in every block type, differential against main's cases above; M4 must go red.

### 17c: `MEDIA:` in tool output: holds-and-proven

Main's intent (521d06975e, #16721, #34608): only deliberate producers auto-append, and only this turn's.
The rewrite binds it to this turn's `text_to_speech` call ids and successful results (`voice.py:133-170`).
Proven by the two voice tests above (they assert an unrelated tool's `MEDIA:` and a failed call never
attach).

### 17d: `@` references: holds-and-proven

Tool output never reaches `expand`; only the typed text does, gated by the explicit approval list. Mutations
M5 (ignore the approval list) and M6 (stop consuming code spans) each turn
`tests/integration/test_rpc_prompt_context.py` red.

### 17e: legacy screenshot markers: holds-unproven; safe by construction (digest-checked kept files only).
No test feeds a user row that spells the markers around a foreign path.

---

## Probe evidence (verbatim lines)

```
probe_prefix:        req 2..6: tools_same=True system_same=True history_extends=True; memory in last prompt: False; skill in last prompt: False
probe_prefix on M1:  req 5: tools_same=True system_same=False history_extends=False first_diff=0
probe_instructions:  req 2: system_same=False history_extends=False / req 3: system_same=False history_extends=False
probe_switch:        request model: other-model | prompt says: ['Model: fake-model']
probe_cwd:           resumed in elsewhere/, prompt: 'Current working directory: .../cwdswitch/work'
probe_anthropic:     live system=[5084+cc, 5666+cc]; resumed system=[10750+cc]
probe_bigimage2:     turn1: model_error | image_too_large (one request, no retry); request 2 (turn 2): image parts=1
probe_neutral:       PluginContext/ImageText/Recalled/Bare: raw_envelope=True; Typed: escaped=True
hermes send:         "`hermes send` is not in this build of Hermes yet."
probe_images_resume: pre-resume 6 pictures; post-resume 3; history extends=False; first changed message index=1 of 12
probe_media:         json -> delivered, text='{"note": }' (main: kept, text unchanged)
```
