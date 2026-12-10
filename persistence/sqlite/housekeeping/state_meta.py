"""``SQLiteStateMetaRepository`` on SQLite: the ``state_meta`` key/value rows, read and written through the store holder's
own ``get_meta``, ``set_meta`` and ``list_meta_prefix``."""

from __future__ import annotations

from typing import Optional

from persistence.housekeeping.state_meta import StateMetaEntry

from .._backend import SQLiteStore, register_repository, translated

__all__ = ["SQLiteStateMetaRepository"]


class SQLiteStateMetaRepository:
    """Core-owned bookkeeping keys of the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    def get(self, key: str) -> Optional[str]:
        """The stored value for ``key`` in this scope, or ``None`` when the key was never set. Empty ``key`` raises
        ``ValueError`` before any store access."""
        if not key:
            raise ValueError("state_meta key must be non-empty")
        with translated():
            return self._store.holder().get_meta(key)

    def set(self, key: str, value: str) -> None:
        """Upsert ``key`` to ``value`` in this scope: a first write creates, a later write overwrites, and a following
        ``get`` reads the latest value. Empty ``key`` raises ``ValueError`` before any store access; a read-only
        assembly refuses with a typed store error and writes nothing."""
        if not key:
            raise ValueError("state_meta key must be non-empty")
        with translated():
            self._store.holder().set_meta(key, value)

    def replace(self, key: str, expected: str, value: str) -> bool:
        """Compare-and-set: write ``value`` only when ``key`` still holds exactly ``expected``; ``True`` when it wrote,
        ``False`` (nothing written) when the key holds anything else or was never set. The check and the write are
        one store operation, so a writer that read ``expected`` loses cleanly to any write made since. Empty ``key``
        raises ``ValueError`` before any store access; a read-only assembly refuses with a typed store error."""
        if not key:
            raise ValueError("state_meta key must be non-empty")
        with translated():
            return self._store.holder().replace_meta(key, expected, value)

    def list_prefix(self, prefix: str) -> tuple[StateMetaEntry, ...]:
        """Every key in this scope that starts with ``prefix`` (wildcard characters are literal; ASCII letters match
        either case, every other character only itself), with its value, in the order the keys were first stored
        (``set`` on a stored key keeps its place); an unmatched prefix reads an empty tuple. Empty ``prefix`` raises
        ``ValueError`` before any store access: this is a bounded read, never an enumeration. Read-only assemblies
        serve this read."""
        if not prefix:
            raise ValueError("state_meta prefix must be non-empty")
        with translated():
            rows = self._store.holder().list_meta_prefix(prefix)
        # The store's LIKE folds ASCII case and reads in table order.
        return tuple(StateMetaEntry(key, value) for key, value in rows)


register_repository("state_meta", SQLiteStateMetaRepository)
