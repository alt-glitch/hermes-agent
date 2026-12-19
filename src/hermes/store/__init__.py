"""SQLite stores on the on-disk schema users already have.

- `db`: `Database`, one file: its writer connection, its schema, the typed busy outcome.
- `records`: typed rows (`SessionRecord`, `MessageRecord`, `UsageDelta`, `StoredSession`, `CompactionGuard`) and
  `HistoryMissing`, the refusal of a session whose rows are fewer than its row counts.
- `sessions`: `SessionStore` over `state.db` (`open_state(home_path)`): create, append, load.
- `session_dump`: whole sessions as stored (backups) and `SessionMatch`, the bulk verbs' selection.
- `retention`: one selection for maintenance previews, estimates and rechecked writes.
- `catalog`: conversations as clients list, read, search, rename, delete and branch them.
- `queries`: `SessionQuery` and `query`, the one listing and search of conversations every surface asks.
- `admissions`: the request ledger: each user input is admitted once by its request id.
- `rooms`: a host's group log. `room_sessions` reserves each member's private transcript in its own store.
- `identity`: a named profile's identity in `state.db`, moved on a rename and settled on a delete.
- `cron`: the cron execution ledger (`open_executions`, `ExecutionLedger`) and its records.
- `kanban`: one board's `kanban.db` (`open_board`, `KanbanStore`, `Task` and its rows).
- `pets`: the profile's installed sprite sheets, their metadata and exports.
- `profile_moves`: recoverable profile moves across the home and shared routing index.
- `projects`: a profile's `projects.db` (`open_projects`, `ProjectStore`, `Project`).
- `repair`: a malformed or write-rejecting `state.db` healed on a snapshot, as `main` heals one.
- `migrate`: the upgrade engine every store file uses; `state_upgrade_steps` holds `main`'s own steps for `state.db`.
- `state_indexes`: this build's own `state.db` indexes, built beside a running server (`IndexBuild`), never on open.
- `schema/`: the DDL of each file, as data.
"""

from hermes.store.db import Database, SchemaMismatch, StoreBusy, StoreError
from hermes.store.identity import IdentityCollision, open_existing_state, purge_profile, rekey_profile
from hermes.store.records import (
    ChatColumns,
    CompactionGuard,
    HistoryMissing,
    MessageRecord,
    SessionRecord,
    StoredSession,
    UsageDelta,
)
from hermes.store.sessions import SessionStore, open_state, stable_prompt

__all__ = [
    "ChatColumns",
    "CompactionGuard",
    "Database",
    "HistoryMissing",
    "IdentityCollision",
    "MessageRecord",
    "SchemaMismatch",
    "SessionRecord",
    "SessionStore",
    "StoreBusy",
    "StoreError",
    "StoredSession",
    "UsageDelta",
    "open_existing_state",
    "open_state",
    "purge_profile",
    "rekey_profile",
    "stable_prompt",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "admissions",
    "approval_history",
    "bot_chat",
    "bot_deliveries",
    "catalog",
    "cron",
    "db",
    "ddl",
    "delegations",
    "foreign",
    "holders",
    "identity",
    "inbox",
    "kanban",
    "kanban_graph",
    "kanban_health",
    "kanban_notifications",
    "kanban_transfer",
    "kanban_triage",
    "kanban_workflow",
    "kanban_writes",
    "lineage",
    "maintenance",
    "metrics",
    "migrate",
    "pets",
    "profile_moves",
    "profile_repair",
    "projects",
    "prompt_refresh",
    "prune_advisor",
    "queries",
    "records",
    "recovery",
    "repair",
    "rescue",
    "retention",
    "room_files",
    "room_grants",
    "room_sessions",
    "rooms",
    "routes",
    "routing_repair",
    "session_dump",
    "session_export",
    "session_rows",
    "sessions",
    "skill_turns",
    "state_indexes",
    "state_meta",
    "sweep",
    "titles",
    "tool_preview",
    "usage",
    "webhook_routes",
    "worktree_pins",
]
