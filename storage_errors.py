"""Storage-failure classification for callers outside the store.

The cause of a failure is a function of its type and codes alone; the one classifier and its tables live in
``persistence.sqlite._state.errors`` (next to the store's own exception classes it must know). These are the views of
it other subsystems import.
"""

from persistence.core.errors import PERSISTENCE_ERROR_CAUSES, StorageFault
from persistence.sqlite._state.errors import (
    SQLITE_CORRUPT_VTAB,
    classify,
    classify_persistence_error,
    is_disk_full_error,
    is_fts_scoped_corruption_error,
    is_lock_contention,
    is_malformed_db_error,
    is_sqlite_lock_error,
)

__all__ = [
    "PERSISTENCE_ERROR_CAUSES",
    "SQLITE_CORRUPT_VTAB",
    "StorageFault",
    "classify",
    "classify_persistence_error",
    "is_disk_full_error",
    "is_fts_scoped_corruption_error",
    "is_lock_contention",
    "is_malformed_db_error",
    "is_sqlite_lock_error",
]
