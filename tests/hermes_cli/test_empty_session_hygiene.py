"""Tests for empty-session hygiene — gemini-cli#27770 port.

Starting the CLI and immediately quitting (or rotating sessions with /new)
used to leave empty untitled rows in the session DB that clutter /resume
and `hermes sessions list`. ``HermesCLI._discard_session_if_empty`` prunes
a just-ended session row only when it never gained resumable content.
"""

import pytest

from gateway.session_ingress_media import native_inputs_root
from session_retention import after_sessions_removed
from tests.fixtures.storage_read import session_row
from tests.fixtures.storage_seed import seed_session
from tests.gateway.fixtures.storage_handles import close_storage_handles, storage_handle


@pytest.fixture()
def store(tmp_path):
    return storage_handle(tmp_path)


class _PruningStore:
    """The CLI's session store as these tests drive it: its empty-session prune deletes through the interface."""

    def __init__(self, persistence):
        self.persistence = persistence

    def delete_session_if_empty(self, session_id, sessions_dir=None):
        if not self.persistence.sessions.is_empty_candidate(session_id):
            return False
        removed = self.persistence.sessions.delete(session_id, media_root=str(native_inputs_root()))
        after_sessions_removed(self.persistence, self.persistence.scope.profile_dir, removed, reason="delete",
                               primary=session_id, sessions_dir=sessions_dir)
        return bool(removed)


class TestCLIDiscardSessionIfEmpty:
    """Wiring tests for HermesCLI._discard_session_if_empty."""

    def _make_cli(self, db):
        from cli import HermesCLI

        cli = HermesCLI.__new__(HermesCLI)
        cli._session_db = db
        cli.conversation_history = []
        return cli





    def test_db_error_swallowed(self, store):
        class Boom:
            def delete_session_if_empty(self, *a, **k):
                raise RuntimeError("locked")

        cli = self._make_cli(Boom())
        assert cli._discard_session_if_empty("x") is False

    def test_in_memory_history_blocks_prune(self, store):
        """The live transcript is authoritative: even if the DB row has no
        flushed messages yet, a CLI holding conversation history must not
        prune the session (covers flush-failed / not-yet-flushed turns)."""
        seed_session(store, "unflushed", "cli", model="test", end_reason="new_session")

        cli = self._make_cli(_PruningStore(store))
        cli.conversation_history = [{"role": "user", "content": "hello"}]
        assert cli._discard_session_if_empty("unflushed") is False
        assert session_row(store, "unflushed") is not None
