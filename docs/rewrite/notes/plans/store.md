
## From gateway (run 4, 2026-12-11): `set_flags(unread=True)` writes NULL; `main` writes 0.0
Found by the gateway-bots helper: `hermes.store.session_rows.set_flags(unread=True)` stores `last_read_at = NULL`,
which `main` reads as "read"; `main` marks a conversation unread with `0.0`. A user who marks a chat unread on this
build and opens `main` (or the desktop reading `main`'s rule) sees it read. `file_in_inbox` (new, gateway-bots,
`rw/gateway` 3630fa4777) writes `0.0` as `main` does.
