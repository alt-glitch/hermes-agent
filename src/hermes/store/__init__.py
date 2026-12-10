"""SQLite stores on the on-disk schema users already have.

- `db`: `Database`, one file: its writer connection, its schema, the typed busy outcome.
- `records`: typed rows (`SessionRecord`, `MessageRecord`, `UsageDelta`, `StoredSession`, `CompactionGuard`).
- `sessions`: `SessionStore` over `state.db` (`open_state(home_path)`): create, append, load.
- `catalog`: conversations as clients list, read, search, rename, delete and branch them.
- `admissions`: the request ledger: each user input is admitted once by its request id.
- `schema/`: the DDL of each file, as data.
"""

from hermes.store.db import Database, SchemaMismatch, StoreBusy, StoreError
from hermes.store.records import CompactionGuard, MessageRecord, SessionRecord, StoredSession, UsageDelta
from hermes.store.sessions import SessionStore, open_state

__all__ = [
    "CompactionGuard", "Database", "MessageRecord", "SchemaMismatch", "SessionRecord", "SessionStore", "StoreBusy",
    "StoreError", "StoredSession", "UsageDelta", "open_state",
]
