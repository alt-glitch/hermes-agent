"""The conversation's title, named as `main` names it from the chat: an instant title derived from
the user's message once the turn's first row is stored, then the model's title (`Session.title`, one
side call) once the turn has been answered, off the chat's thread. Each of the first three user
turns tries until a model title or the user's own (`/title`) holds; the store keeps the higher
authority (`derived` < `llm` < `user`). The chrome reads the title back from `state.db` as `main`'s
does (polled at most every 1.5 s on a repaint); a title this process stores calls *on_titled* with the
conversation's id, so the chrome shows it on its next repaint instead of after the poll interval.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.ids import SessionId
from hermes.core.ids import session_id as parse_session_id

if TYPE_CHECKING:
    from hermes.agent import Session
    from hermes.store.catalog import Catalog

log = logging.getLogger(__name__)

_TURNS = 3   # a title the model has not given yet is tried on this many user turns
# A conversation `chat -q` started stays untitled, also when the REPL continues it: `main` freezes "one-shot" on
# the session (`agent/oneshot_footprint.py`: "a property of the SESSION, not of one admission").
_ONESHOT = "oneshot"


class Titler:
    def __init__(self, home: Path, on_titled: Callable[[SessionId], None] = lambda session_id: None) -> None:
        self.home = home
        self.on_titled = on_titled

    def started(self, session_id: str, text: str) -> None:
        """The turn's user row is stored: the instant title, when the conversation has none."""
        from hermes.agent import titles

        derived = titles.derive(text)
        if derived is None:
            return
        self._with_catalog(lambda catalog: self._derive(catalog, session_id, derived))
        self.on_titled(parse_session_id(session_id))

    def answered(self, session: Session, text: str) -> None:
        """The turn was answered: ask for the model's title in the background."""
        from hermes.agent import titles

        if not titles.titleable(text) or not self._wanted(session.id):
            return
        threading.Thread(target=self._name, args=(session, text), name="hermes-title", daemon=True).start()

    def rename(self, session_id: str, title: str) -> tuple[bool, str]:
        """The user's own title (`/title` before the first message): (stored, why it was refused)."""
        from hermes.store.sessions import SessionStore, TitleRefused, open_state

        db = open_state(self.home)
        try:
            stored = SessionStore(db).rename(session_id, title)
            self.on_titled(parse_session_id(session_id))
            return stored, ""
        except TitleRefused as refused:
            return False, str(refused)
        finally:
            db.close()

    def _wanted(self, session_id: str) -> bool:
        def check(catalog: Catalog) -> bool:
            row = catalog.get(session_id)
            if row is None or row.title_source in ("llm", "user") or row.source == _ONESHOT:
                return False
            return not (row.title and catalog.user_turns(row.id) > _TURNS)

        return bool(self._with_catalog(check))

    @staticmethod
    def _derive(catalog: Catalog, session_id: str, derived: str) -> None:
        row = catalog.get(session_id)
        if row is not None and row.title is None and row.source != _ONESHOT and catalog.user_turns(row.id) <= _TURNS:
            catalog.auto_title(row.id, derived, "derived")

    def _name(self, session: Session, text: str) -> None:
        try:
            titled = session.title(text)
        except Exception:   # a title is a nicety: the derived one stays
            log.debug("titling %s failed", session.id, exc_info=True)
            return
        if titled is not None:
            self._with_catalog(lambda catalog: catalog.auto_title(session.id, *titled))
            self.on_titled(parse_session_id(session.id))

    def _with_catalog[T](self, use: Callable[[Catalog], T]) -> T | None:
        from hermes.store.catalog import Catalog
        from hermes.store.sessions import open_state

        db = open_state(self.home)
        try:
            return use(Catalog(db))
        except Exception:
            log.debug("could not title the conversation", exc_info=True)
            return None
        finally:
            db.close()


__all__ = ["Titler"]
