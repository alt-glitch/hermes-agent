# mcp_connection: one connection to one MCP server

Bug class: TS15 (MCP connection lifecycle: park, revive, breaker and reconnect), ~96 fixes in
`main`'s history (`notes/bugclasses/tools-skills-terminal.md`).

## Invariants

- `AtMostOneAttempt`: at most one transport of a connection is being opened at any time.
- `NeverReplayed`: a write call whose transport died after it was sent runs at most once.
- `ReloadRevives`: a reload while the server is up never leaves the connection parked.
- `NoRetryStorm` (new only): a connection parked on refused credentials or a broken command starts
  no attempt by itself.
- `DropBudget` bounds consecutive reconnects without a reply or a full keepalive interval.
  Discovery alone cannot clear the count. Once the budget is exhausted the connection parks
  until a caller wakes it or the probe timer fires.
- `MovesFollowTheTable` (new only): every state change is a row of `TABLE`
  (`src/hermes/tools/mcp/client/lifecycle.py`).

## Old code ↔ constants of `McpConnectionOld`

| constant | `main` | fixed by |
|---|---|---|
| `RaceyStart` | `tools/mcp/manager.py` discovery pass and `handlers._acquire_call_server` → `runtime._wake_if_disconnected` both read `_in_connect_attempt` / `connecting`, then spawn | b5ca19118e (guard) |
| `Replay` | `handlers._handle_stdio_child_exited_and_retry` before 144b86ef48 re-ran the call on the respawned child | 144b86ef48 |
| `ReloadIgnoresPark` | `connection.py:_park` waits `_next_park_probe_timeout()` (300 s doubling to 3600 s); `/reload-mcp` keeps an unchanged parked server parked | open in `main`; the new hub rebuilds a parked connection on every refresh |

`McpConnectionOld_Fixed.cfg` switches all three off and passes, so each failing config shows one
behaviour.

## New code ↔ actions

| action | code |
|---|---|
| `Start`, `Retry`, `Probe` | `_connection.Connection._supervise` (the only caller of `_attempt`) |
| `Connected`, `Failed` | `Connection._attempt`, `Connection._failed` → `Lifecycle.failure` |
| `Dropped` | `Connection._on_closed` (the session's transport reported its end) |
| `Recycle` | `Connection._watch_locked` (idle and lifetime limits, never with a call in flight) |
| `Reload` | `hub.Hub.refresh` (`_revive`, `wake`) |
| `LostInFlight` | `_calls._stdio_died` / `_calls._recover`: outcome uncertain, never resent |

The Python twin is `tests/property/test_tools_mcp_lifecycle.py`, which drives the real
`Connection` and call path against an in-process server.
