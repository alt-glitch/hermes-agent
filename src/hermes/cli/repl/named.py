"""Reserve a title once for `chat -c NAME --create-if-missing`.

The first real turn fills the reserved row, preserving the user title. A failed start can be
retried by name without making up another session or handing an empty row to Session.resume.
"""

from pathlib import Path

from hermes.core.clock import Instant
from hermes.core.ids import new_local_session_id
from hermes.store.catalog import SessionExists, TitleTaken
from hermes.store.session_rows import Reservation, reserve
from hermes.store.sessions import TitleRefused, clean_title, open_state


def claim(home: Path, name: str, source: str) -> str | None:
    db = open_state(home)
    try:
        if not (title := clean_title(name)):
            return None
        entry = Reservation(id=new_local_session_id(), source=source, title=title, system_prompt=None, lock=None,
                            at=Instant.now().epoch_seconds)
        reserve(db, entry)
        return entry.id
    except (SessionExists, TitleTaken, TitleRefused):
        return None
    finally:
        db.close()


def failure(name: str) -> str:
    return f"No session found matching '{name}' and a new titled session could not be created."
