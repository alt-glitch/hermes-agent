# Plan: platforms (messaging adapters + adapter base)

Lead: `platforms`. Worktree `/home/dev/workspaces/_refs/wt/platforms`, branch `rw/platforms`.
Paths: `gateway/platforms/` (base + shared helpers + the webhook/msgraph adapters; NOT `api_server*`,
which the survey assigns to the gateway lead's `api_server/`), `plugins/platforms/`, `scripts/whatsapp-bridge/`
(moves into `plugins/platforms/whatsapp/bridge/`).

Inputs: survey `notes/arch/gateway-cron.md` (sec 2.3, 2.6, 5 row 4, 6 "names and limits", 7, 9),
bug classes `notes/bugclasses/gateway-delivery.md` (GD-01, 02, 03, 05, 07, 10, 12, 14-16).
Note: the kickoff's "GD-10 Matrix split-send retries" is GD-07 in the bug-class file (GD-10 is restart
redelivery, a runner concern). I encode the Matrix split send as GD-07.

## Starting facts (measured 2026-12-10 at 048d63d80b)

| Path | source lines |
|---|---:|
| `gateway/platforms/` | 21,823 (of which `api_server*` 10,041 not mine; mine 11,782) |
| `plugins/platforms/` | 62,944 (21 adapters; telegram 15.4k, discord 9.7k, slack 8.6k, matrix 3.9k) |
| `scripts/whatsapp-bridge/` | 3,054 source + 2,281 test |

Verification assets already in tree: `tests/fakes/platforms/{telegram,discord,slack}_standin.py` (real
HTTP/WS servers shaped per platform API, driven through the real SDKs) and the e2e contract suite
`tests/e2e/core/platforms/` (gateway child + stand-in + fake LLM). Baseline run: see
`_refs/tmp/platforms/e2e_base.log`. Telegram/discord/slack SDKs are installed in the venv; mautrix
(Matrix) and most others are not.

## Core types (data first)

Owned by the gateway lead (contract module, not yet written): `ChatRef`, `Inbound`, `Outbound`,
`SendResult`, `AdapterCaps`. Until `rw/gateway` has them I work in `gateway/platforms/` with
shapes chosen to drop in:

```python
@dataclass(frozen=True, slots=True)
class SplitPolicy:            # per-platform text policy: the part of AdapterCaps chunking reads
    max_len: int              # in len_fn units
    len_fn: Callable[[str], int] = len      # len | utf16_len | utf8_len
    indicators: bool = True   # " (i/n)" suffixes on multi-part sends
    fences: bool = True       # close/reopen ``` across parts (platform renders code blocks)

class Wait:                   # Retry-After / FloodWait, parsed once
    @staticmethod
    def parse(raw: object, *, cap: float = 3600.0) -> float | None   # total; finite; 0 <= r <= cap

# SendResult (existing dataclass in base.py) gains:
    delivered_prefix: str | None      # raw text already visible when success=False after k>0 parts
    pending_parts: tuple[str, ...]    # rendered parts not yet delivered; the only thing a retry sends
```

Chunks are built by one splitter (`gateway/platforms/chunking.py`): parse into blocks once (fence,
table, paragraph/line), pack whole blocks, split an oversized block by its own rule (fence by lines,
never stripped, close/reopen with the same info string; table by rows, header repeated; prose at
blank line > newline > space outside inline code and links > hard cut at a code-point boundary).
Budgets are computed from the rendered form (prefix + body + suffix + indicator).

Split send: adapters implement `send_part(chat_id, text, *, reply_to, metadata, index) -> SendResult`;
base `send_text_parts()` renders parts with the adapter's `SplitPolicy` and sends from the first
undelivered part; `_send_with_retry` resumes from `pending_parts` only. A part is posted until it is
`ok`, and never again after.

## Module list (target lines)

| Module | Job | Budget |
|---|---|---:|
| `gateway/platforms/chunking.py` | the block splitter + `SplitPolicy` | 300 |
| `gateway/platforms/wait.py` | `Wait.parse` (all Retry-After / FloodWait / `retry_after` json) | 60 |
| `gateway/platforms/base.py` | adapter base: send/retry/resume, typing loop, media, processing hooks | 3,000 (from 4,626) |
| `gateway/platforms/reactions.py` | one processing-reaction lifecycle (start/success/failure/cancel policy as data) | 80 |
| `gateway/platforms/supervisor.py` | one reconnect/backoff loop (replaces 9 copies) | 80 |
| `gateway/platforms/helpers.py`, `_shared.py`, `event.py` | shrink; chunking helpers move out | 1,500 (from 2,549) |
| adapters | translate events, translate sends, declare caps | 30,000 |

## Units of work (ordered; tick as they land)

- [x] U1 plan (this file)
- [x] U2 (186cb694e9) move `scripts/whatsapp-bridge/` to `plugins/platforms/whatsapp/bridge/`; fix every reference
      (resolver, doctor, update zip, bundles payload, CI classifier, justfile, workflows, docs, .gitignore);
      the `HERMES_HOME/scripts/whatsapp-bridge` mirror path stays (user state with node_modules).
      Check: `node --test plugins/platforms/whatsapp/bridge/*.test.mjs` (if deps), resolver points at it.
- [x] U3 (2b715e7581) chunker: `chunking.py` replaces `base_chunking.py` and the helpers.py chunker family where
      callers are mine; `truncate_message` stays as the facade name. Fixes GD-01.
      Check: `tests/property/test_platforms_chunking.py` (+ broken variant), e2e long-reply scenarios.
- [x] U4 (2b715e7581, 9c01b50528: value reading now `gateway.contract.Wait.parse`) `Wait.parse` replaces the Retry-After parsers in my paths (discord `_extract_discord_retry_after`,
      `standalone_rest._seconds`, `signal_rate_limit`, slack `_retry_after_from_exc`, telegram flood parsing).
      Fixes GD-12 in my paths. Check: `tests/property/test_platforms_wait.py`.
- [ ] U5 split send with resume: `SendResult.pending_parts/delivered_prefix`, base `send_text_parts`,
      `_send_with_retry` resume; Matrix (GD-07 confirmed) and every adapter whose `send` is
      "split + loop" moves to `send_part`. Check: `tests/property/test_platforms_split_send.py`
      (every migrated adapter class, generated failure index and error class, exactly-once).
- [ ] U6 subtraction: comment archaeology (`#NNNN` explanations, history narration), dead code,
      flags nobody sets, test-only branches (`object.__new__` tolerances) across my paths.
- [ ] U7 shared lifecycles: processing reactions (6 copies), typing loop (Discord 12 s loop on top of
      base 2 s), reconnect supervisor (9 copies).
- [ ] U8 verification against recorded-shape fakes for adapters beyond telegram/discord/slack
      (HTTP: signal, mattermost, sms/twilio, ntfy, bluebubbles, line, ...; SDK: thinnest fake).
- [~] U9 merged `rw/gateway` (4ecfaa0f83). The runner does not yet call adapters with `Outbound`/contract
      `SendResult`; adapters keep `base.SendResult` until it does (the contract's `parts_landed` = our `parts_delivered`).
- [ ] U10 standalone senders -> adapter in send-only mode (needs gateway `outbound/` cooperation).
- [ ] U11 manifest-driven setup wizards.
- [ ] U12 delete old tests whose imports are gone; port e2e suites.

## Contracts preserved and how each is checked

| Contract | Check |
|---|---|
| per-platform user-visible send/receive (text, media, threads, reactions, typing, edits, drafts) | e2e contract suite (telegram/discord/slack stand-ins); U8 fakes for others |
| markdown rendering per platform, `(i/n)` indicators, fence reopen with language | property tests + e2e long reply |
| config keys / env var names | untouched names; `plugin.yaml` `requires_env/optional_env` unchanged; contract check |
| setup wizard prompts | contract snapshot; U11 compares prompt sequences before/after |
| optional SDKs (unconfigured platform imports nothing) | `python -X importtime -c 'import gateway.platforms.base'` shows no SDK |

## Bug classes encoded

| Class | Test | Status |
|---|---|---|
| GD-01 chunking | `tests/property/test_platforms_chunking.py` | encoded; 5 broken variants fail |
| GD-07 split send exactly-once (Matrix) | `tests/property/test_platforms_split_send.py` (rigs per adapter) | encoded; baseline whole-payload resend fails |
| GD-12 Retry-After total and bounded | `tests/property/test_platforms_wait.py` | encoded; 4 broken variants fail |
| reconnect backoff bounded/reset/stop | `tests/property/test_platforms_supervisor.py` | encoded; 5 broken variants fail |
| GD-02 markup conversion | differential vs spec validator (`_refs/tmp/gd/mdv2.py`) | later, if time |
| GD-03 session key | runner-owned (`gateway/session.py`); not in my paths | skip, gateway lead |
| GD-05, GD-10 | runner admission / restart | skip, gateway lead |
| GD-14 authz drift | adapters keep early gates; differential test if time | later |
| GD-15 thread routing | reply target per adapter send | later |
| GD-16 profile scope | adapters read secrets via `get_scoped_secret` | later |

## Decisions

- D1 `api_server*.py` stays untouched: it is the HTTP API surface, the gateway plan owns `api_server/`.
- D2 Chunker lives in `gateway/platforms/chunking.py` until `hermes_core.text.split_message` exists;
  then the generic primitive moves there and this keeps the policy (limits, len fns, dialect).
- D3 Whitespace contract of a split: outside fences, whitespace at a cut is dropped; inside a fence the
  cut newline is replaced by the synthetic close/reopen, nothing else changes.
- D4 Indicators ` (i/n)` count against the limit; the reserve is exact for the actual n.
- D6 An `(i/n)` indicator after a closing fence goes on its own line: text after a fence on the same
  line keeps the fence open (Telegram already did this; every platform now gets the valid form).
- D7 Telegram's polling recovery stays its own code (escalates to adapter rebuild after 10 tries, separate
  409 ladder, stall and dispatch watchdogs); `supervisor.supervise` serves the simple loops.
- D5 `SendResult.raw_response["partial_overflow"/"delivered_prefix"]` keep being written for the
  gateway's stream consumer until the gateway contract carries `delivered_prefix` as a field.

## Facade kept for other subsystems

`gateway.platforms.base`: `BasePlatformAdapter`, `SendResult`, `MessageEvent`, `MessageType`,
`Platform`, `SessionSource`, `PlatformConfig`, `utf16_len`, `cache_*`, `merge_pending_message_event`,
`truncate_message` (static method), proxy helpers; `gateway.platforms.helpers` names imported by
`gateway/` (`MessageDeduplicator`, `split_text_fence_aware`, `ThreadParticipationTracker`, ...).

## Misaligned behavior fixed

- Plain-text fallback sent `content[:3500]` and reported success: the tail was silently lost. It now sends the
  whole reply through the split path.
- Code inside fences lost leading indentation on continuation parts; parts exceeded the limit at small limits (GD-01).
- `Retry-After: inf`/`1e400`/NaN/timedelta crashed or slept forever in discord/slack/signal/telegram (GD-12);
  Discord's typing loop slept an uncapped hint.
- Matrix split send re-sent the head after a mid-message connection error (GD-07).

## Outside my paths

- `gateway/stream_consumer_fallback.py`, `gateway/run_turn_progress.py`: call `split_text_fence_aware(text, limit, len_fn)`
  (the old flags are gone with the old chunker).
- U2 references: `hermes_cli/doctor_tools.py`, `hermes_cli/update_cmd_zip.py`, `gateway/session_envelope.py` (comment),
  `justfile`, `.github/workflows/osv-scanner.yml`, `.gitignore`, `scripts/ci/classify_changes.py`, `scripts/bundles/payload.py`,
  docs (`cli-internals.md`, CONTRIBUTING*.md) and their tests. For `pm`: `scripts/bundles/payload.py` `SNAPSHOT_RUNTIME_TREES`
  now names a tree no exclusion hides (the mechanism can go); wheels never carried the bridge (pyproject package-data
  lists only plugin manifests), unchanged.
