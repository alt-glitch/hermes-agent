"""`hermes sessions discard` and `hermes sessions adopt`: the two verbs `main` built for its gateway-owned sessions.

`discard` (`main`'s `hermes_cli/sessions_discard.py`): a turn whose process died mid-way is left with an input whose
outcome is unknown. Here such an input never blocks the session (the next message runs), so acknowledging it only
clears the record; the lost input is not replayed. The words and exit codes are `main`'s.

`adopt` (`main`'s `hermes_cli/sessions_adopt.py`): in `main`, chats written before the gateway owned sessions had
to be claimed once by a native client before the webapp could continue them. This version keeps no ownership
receipts: every chat in the profile's store is open to the profile's clients as it stands, so there is nothing to
adopt; the command says so plainly and changes nothing.
"""

import sqlite3
import sys
from contextlib import closing
from typing import TYPE_CHECKING

from hermes.cli.commands.sessions import _with_store
from hermes.store.admissions import Admissions

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsAdopt, SessionsDiscard
    from hermes.store.sessions import SessionStore

NOTHING_TO_ADOPT = ("Nothing to adopt: in this version every chat in this profile is open to its gateway's clients "
                    "(the Webapp included) as it is; {count} chat(s) found, none changed.")


def _by_title(store: SessionStore, name: str) -> str | None:
    row = store.db.read(lambda conn: conn.execute("SELECT id FROM sessions WHERE title = ? ORDER BY started_at DESC "
                                                  "LIMIT 1", (name,)).fetchone())
    return None if row is None else str(row[0])


def _confirm(session: str, rows: list[str]) -> bool:
    print(f"Discard {len(rows)} lost turn(s) on session {session}? They are acknowledged, not replayed.")
    for row in rows:
        print(f"  {row}")
    try:
        return input("Proceed? [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def discard(ctx: Context[SessionsDiscard]) -> int:
    """Acknowledge a session's lost turns (unknown admissions): every one, or those named by `--admission`."""
    args = ctx.args

    def run(store: SessionStore) -> int:
        session = store.resolve_id(args.session) or _by_title(store, args.session)
        if session is None:
            print(f"Error: No session found matching '{args.session}'. Use 'hermes sessions list' to see available "
                  "sessions.", file=sys.stderr)
            return 1
        ledger = Admissions(store.db)
        unknown = ledger.unknown(session)
        chosen = unknown
        if args.admission:
            wanted = set(args.admission)
            chosen = [row for row in unknown if row.id in wanted]
            if missing := sorted(wanted - {row.id for row in chosen}):
                print("Error: Not an unknown (lost) admission of this session: " + ", ".join(missing),
                      file=sys.stderr)
                return 1
        if not chosen:
            print(f"Nothing to discard: session {session} has no unknown admission.")
            return 0
        if not args.yes:
            if not sys.stdin.isatty():
                print("Refusing to discard without confirmation on a non-interactive stdin; pass --yes.",
                      file=sys.stderr)
                return 2
            if not _confirm(session, [row.id for row in chosen]):
                print("Cancelled; nothing was discarded.")
                return 1
        for row in chosen:
            ledger.finish(row.id, "discarded")
            print(f"Discarded {row.id}")
        return 0

    return _with_store(ctx, "discard", run)


def adopt(ctx: Context[SessionsAdopt]) -> int:
    """Nothing to adopt in this version (module docstring): the count of the profile's chats, nothing changed."""
    path = ctx.home.path / "state.db"
    count = 0
    if path.exists():
        try:
            with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
                count = conn.execute("SELECT COUNT(*) FROM sessions WHERE parent_session_id IS NULL").fetchone()[0]
        except sqlite3.Error as error:
            print(f"Error: could not read {path}: {error}", file=sys.stderr)
            return 1
    print(NOTHING_TO_ADOPT.format(count=count))
    return 0
