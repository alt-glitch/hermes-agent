"""`Plugin.sessions`: read-only facts about the profile's stored sessions, for plugin code.

The reads are the store's (`hermes.store.peek`): read-only, never failing (a missing, locked or foreign file
answers None or empty), a conversation's lineage by the store's own rule. Here they become the SDK's values.
"""

from collections.abc import Sequence
from pathlib import Path

from hermes_plugin import SessionFacts

from hermes.core.ids import InvalidId, SessionId, stored_session_id
from hermes.store.peek import Peek, SessionHead


class StoredSessions:
    def __init__(self, home_path: Path) -> None:
        self.peek = Peek(home_path)

    def get(self, session_id: str) -> SessionFacts | None:
        session = _session(session_id)
        head = None if session is None else self.peek.head(session)
        return None if head is None else _facts(head)

    def lineage(self, session_id: str) -> tuple[str, ...]:
        session = _session(session_id)
        return (self.peek.lineage(session) if session else ()) or ((session_id,) if session_id else ())

    def delegator(self, session_id: str) -> str:
        seen = {session_id}
        current = session_id
        while (facts := self.get(current)) is not None and facts.delegated and facts.parent not in seen:
            seen.add(facts.parent)
            current = facts.parent
        return current

    def resolve(self, name_or_id: str) -> str | None:
        return self.peek.resolve(name_or_id)

    def latest(self, sources: Sequence[str] = ()) -> str | None:
        return self.peek.latest(sources)


def _session(text: str) -> SessionId | None:
    """What plugin code named, as a stored session id (None: no session can have that id)."""
    try:
        return stored_session_id(text)
    except InvalidId:
        return None


def _facts(head: SessionHead) -> SessionFacts:
    return SessionFacts(id=head.id, source=head.source, title=head.title, cwd=head.cwd, parent=head.parent,
                        delegated=head.delegated, client=head.client, started_at=head.started_at)
