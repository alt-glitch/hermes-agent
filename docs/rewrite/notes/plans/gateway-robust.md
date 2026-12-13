# Plan: gateway-robust (helper of `gateway`, run 4 item 4)

Worktree `/home/dev/workspaces/_refs/wt2/gateway-robust`, branch `rw/gateway-robust` (from `rw/gateway` 59798bfea8),
wrapper `/home/dev/workspaces/_refs/wt2/gateway-robust.sh`, scratch `/home/dev/workspaces/_refs/tmp/gateway-robust/`
(broken variants in `broken/`). I write: `tests/property/test_gateway_flap.py`, `tests/**/test_gateway_robust_*.py`,
this file; I may edit `_supervise.py`, `_ledger.py`, `_egress.py`, `platforms/loopback.py` (additive). Edits in the
lead's files (`_runtime.py`, `_feed.py`, `_assemble.py`, `_host.py`, `_cron.py`) are listed under "Edits in the
lead's files" below, a few lines each.

## Restated

The gateway is what a person running Hermes as a bot depends on while the world misbehaves. Five conditions:

1. **A flapping platform** (Wi-Fi drops, the platform's edge resets sockets). The user should see: their messages
   answered once, late at worst; each answer shown once (a copy whose first send's fate was unknown says
   "(possible duplicate)", D9). Never: a reconnect hot loop eating a core, a message lost because it arrived while
   the socket was half-dead, an answer lost because the platform was down when it was ready, a reply sent twice
   unmarked. Hard: the drop and a write race (a send leaves, the socket dies before the answer): the gateway cannot
   know whether the user saw it; and a refusal caused by the outage looks like any other refusal.
2. **20 platforms configured, 3 reachable** (a user who set up many bots, most of whose servers are off).
   The gateway must reach its ready line at once, serve the 3, keep retrying the 17 at a bounded cadence without
   starving the loop or filling the log (one line per state change), and `hermes gateway status` /
   `gateway_state.json` must say which are connected and which are retrying and why. Hard: a retry is not news; a
   change of state is.
3. **A full disk.** Every write can fail: the inbound ledger, the route store (`state.db`), `sessions.json`, the
   media cache, the log, `gateway_state.json`. Never: lose a message we acknowledged to the platform, crash or
   crash-loop, flood the journal. The user should hear that the disk is full (in `main`'s words, c4181d1bef) and
   get their answer once space returns. Hard: telling the user needs no disk, but deciding not to acknowledge
   the platform's message (so it is redelivered later) must hold for every adapter.
4. **The wall clock jumps** by hours (NTP fixing a Pi with no RTC, a VM resumed). Durations measured inside one
   process (settle/burst timers, typing cadence, retry-after, backoff, the "gone chat is retried after an hour"
   rule) must use the monotonic clock; wall time only where a platform's timestamp or a cross-process record needs
   it. Never: drop a just-admitted message as "an hour old", re-admit a message (duplicate turn) after a jump.
5. **A send slower than the next turn.** Per chat, the order of replies is the order of turns; the second reply
   never overtakes the first and none is lost.

## References read (untrusted, read only)

- Home Assistant `homeassistant/config_entries.py:826-870` (`ConfigEntryState.SETUP_RETRY`, `wait = min(2**tries*5,
  600)`, a server's retry-after as a floor capped at a day, 50-500 ms jitter, scheduled on `loop.call_at`, i.e.
  monotonic) and `helpers/update_coordinator.py:516-610` (`last_update_success`: the error is logged once when the
  state flips, "recovered" once when it flips back). Taken: an explicit link state (enum) with the reason, the
  capped exponential backoff with jitter, logging on state change only. Rejected: HA's 10-minute ceiling (a chat
  bot down 10 minutes after a blip is worse than a retry a minute; `main` uses 300 s, run 1 chose 60 s: kept 60 s).
- anyio `src/anyio/_backends/_asyncio.py` (`CancelScope` deadlines on `loop.time()`) and httpx `httpx/_config.py`
  (`Timeout(connect, read, write, pool)`: a timeout per phase, as data). Taken: every in-process duration on the
  loop's clock (`loop.time()`, monotonic), deadlines not sleeps-plus-wall-time; a write that outlives its budget
  is an *unknown* write (the request left), never a refusal. Rejected: a general timeout object per adapter (the
  adapters own their HTTP timeouts already; the gateway needs only the write budget and the link state).
- `main`: `gateway/run_adapters.py:735-930` (reconnect watcher, 30 s -> 300 s, `platform_state="retrying"` with
  `error_message`, a log line per retry), `gateway/delivery_ledger.py` (a final reply refused while the platform is
  down is redelivered after the reconnect with `RECONNECTED_MARKER`; an attempting send is redelivered marked),
  `gateway/run_adapters_recovery.py:57-75` (`discount_suspended_wait`: monotonic time across a suspend),
  `gateway/session_settlement_recovery.py:255-300` (full disk: the reply is shown with a plain warning, settlement
  retried every 2 s, c4181d1bef, 06588785b3).

## Findings, before any fix (each shown by a test)

(filled per condition below)

## Edits in the lead's files

(none yet)

## Progress log

- 2026-12-11: read the brief, plan, bug classes, `main`'s reconnect watcher, delivery ledger and full-disk
  settlement, HA config entries / update coordinator, anyio deadlines, httpx timeouts. Plan written.
- 2026-12-11 afternoon (the gateway lead, continuing this draft after the stop): reset onto `rw/gateway` 2b82f8ce82,
  draft files taken; the supervisor part went to `rw/gateway` first (82f6d60b86, with compat-d's state+why). Commits
  c0840774a1, def102a149 on `rw/gateway-robust`. Broken variants in `_refs/tmp/gateway/broken/run4/`. Not done: the full
  disk condition (no test, no change).
