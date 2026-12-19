"""Preview from a read-only snapshot, confirm, then let the writer recheck every target."""

import time
from dataclasses import astuple, replace
from typing import TYPE_CHECKING

from hermes.cli.commands.sessions import (
    _confirm,
    _dim,
    _with_store,
    filters,
    with_reader,
)
from hermes.core import liveness
from hermes.core.profiles.ownership import ProfileOwner
from hermes.plugins import notify_session_end
from hermes.rpc import maintenance
from hermes.store import holders, retention
from hermes.store.session_dump import SessionMatch
from hermes.store.sessions import DeleteRefused

if TYPE_CHECKING:
    import sqlite3

    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsArchive, SessionsPrune
    from hermes.store.sessions import SessionStore


def archive(ctx: Context[SessionsArchive]) -> int:
    return _run(ctx, retention.Archive(ctx.args.include_open))


def prune(ctx: Context[SessionsPrune]) -> int:
    owner = bool(liveness.gateway(ctx.home.path) or liveness.gateway(ctx.home.root))
    if ctx.args.never_active:
        raw = ctx.args.older_than
        seconds = filters.duration_seconds(raw) if raw is not None else 30 * 86400
        if seconds is None:
            print(f"Error: --older-than '{raw}' is not a duration. "
                  "Use a bare number of days or a form like '2d' / '1w'.")
            return 1
        profile = ProfileOwner.bind(ctx.home.path)
        policy = retention.NeverActive(time.time() - seconds)
        days = seconds / 86400
        empty = f"No never-active keyed sessions older than {days:g} day(s)."
        criteria = SessionMatch()
        found = with_reader(ctx, "prune", lambda reader: reader.db.read(
            lambda conn: retention.preview(conn, criteria, policy)), empty=empty)
        if isinstance(found, int):
            return found
        if not found.rows:
            print(empty)
            return 0
        print(f"{len(found.rows)} never-active keyed session(s) older than {days:g} day(s) "
              "— no messages, tokens, tool calls or title:")
        shown = found.rows if ctx.args.dry_run else found.rows[:15]
        for row in shown:
            print(f"  {row.id}  {filters.format_epoch(row.activity):<17} {row.source or '-':<10} "
                  f"{row.session_key or '-'}")
        if len(found.rows) > len(shown):
            print(_dim(f"  … {len(found.rows) - len(shown)} more", ctx.environ))
        if ctx.args.dry_run:
            print("Dry run — nothing deleted.")
            return 0
        if not ctx.args.yes:
            refused = _confirm(f"Delete {len(found.rows)} session(s)? [y/N] ", declined="Aborted.")
            if refused is not None:
                return refused
        return _commit(ctx, criteria, policy, found, owner, profile)
    return _run(ctx, retention.Prune(ctx.args.include_archived, ctx.args.include_pinned), owner)


def _notes(plan: retention.Preview, deleting: bool) -> None:
    if n := plan.pinned:
        how = ("Pass --include-pinned to delete them anyway, or unpin first with `hermes sessions unpin <id>`."
               if deleting else "Unpin first with `hermes sessions unpin <id>` to include them.")
        print(f"Note: {n} pinned session{'' if n == 1 else 's'} also match these filters but will NOT be "
              f"{'deleted' if deleting else 'archived'} (pin is a keep flag). {how}")
    if n := plan.opened:
        noun = "session" if n == 1 else "sessions"
        if deleting:
            print(f"Note: {n} open {noun} also match these filters but will be skipped because prune only deletes "
                  "ended sessions. Use `hermes sessions delete <id>` to remove one explicitly.")
        else:
            print(f"Note: {n} matching {noun} still open — skipped because archive defaults to ended sessions. "
                  "Use --include-open to archive them too.")


def _run(ctx: Context[SessionsArchive] | Context[SessionsPrune], policy: retention.Archive | retention.Prune,
         owner: bool = False) -> int:
    deleting = isinstance(policy, retention.Prune)
    action = "prune" if deleting else "archive"
    now = time.time()
    try:
        criteria = filters.parse(ctx.args, now)
    except ValueError as error:
        print(f"Error: {error}")
        return 1
    if deleting and not filters.any_given(ctx.args):
        criteria = replace(criteria, last_active_before=now - 90 * 86400)
    if not deleting and not any(astuple(criteria)):
        print("Refusing to archive every ended session: pass at least one "
              "filter (e.g. --newer-than 5h, --source cli, --title codex).")
        return 1
    profile = ProfileOwner.bind(ctx.home.path)
    description = filters.describe(criteria)
    empty = f"No sessions match ({description})."
    found = with_reader(ctx, action, lambda reader: reader.db.read(
        lambda conn: retention.preview(conn, criteria, policy)), empty=empty)
    if isinstance(found, int):
        return found
    _notes(found, deleting)
    rows = found.rows
    if not rows:
        print(empty)
        return 0
    span = (f"oldest activity {filters.format_epoch(rows[0].activity)}, "
            f"newest activity {filters.format_epoch(rows[-1].activity)}")
    if ctx.args.dry_run or not ctx.args.yes:
        print(f"{len(rows)} session(s) match ({description}; {span}):")
        shown = rows if ctx.args.dry_run else rows[:15]
        for row in shown:
            model = (row.model or "-").split("/")[-1][:24]
            print(f"  {row.id}  {filters.format_epoch(row.activity):<17} {row.source:<10} {model:<24} "
                  f"{row.messages:>4} msgs  {row.title[:36]}")
        if len(rows) > len(shown):
            print(_dim(f"  … {len(rows) - len(shown)} more", ctx.environ))
        if ctx.args.dry_run:
            print(f"Dry run — nothing {'deleted' if deleting else 'archived'}.")
            return 0
        verb = "Delete" if deleting else "Archive"
        refused = _confirm(f"{verb} these {len(rows)} session(s) ({span})? [y/N] ")
        if refused is not None:
            return refused
    return _commit(ctx, criteria, policy, found, owner, profile)


def _commit(ctx: Context[SessionsArchive] | Context[SessionsPrune], criteria: SessionMatch,
            policy: retention.Archive | retention.Prune | retention.NeverActive, plan: retention.Preview,
            owner: bool, profile: ProfileOwner) -> int:
    if problem := profile.problem():
        print(problem)
        return 1
    action = "archive" if isinstance(policy, retention.Archive) else "prune"

    def report(deleted: int, routes: int, skipped: int) -> int:
        if isinstance(policy, retention.Archive):
            print(f"Archived {len(plan.rows)} session(s). They're hidden from listings "
                  "but fully recoverable (nothing was deleted).")
        elif isinstance(policy, retention.NeverActive):
            print(f"Deleted {deleted} never-active session(s) and {routes} stale routing entr(ies).")
            if skipped:
                print(f"Skipped {skipped} session(s) with a live turn or compression lock.")
        else:
            print(f"Pruned {deleted} session(s).")
        return 0

    if not isinstance(policy, retention.Archive) and (
        owner or liveness.gateway(ctx.home.path) or liveness.gateway(ctx.home.root)
    ):
        try:
            result = maintenance.prune(ctx.home, criteria, policy, plan.reviewed)
        except maintenance.OwnerFailure as error:
            print(f"Error: {error} Run `hermes sessions prune --dry-run` to review the current sessions.")
            return 1
        return report(result.deleted, result.routing_deleted, result.skipped)

    # A preview, invalid filter or declined confirmation never opens a local writer.
    # Check just before opening it, since another process may start during confirmation.
    if (not isinstance(policy, retention.Archive) and not getattr(ctx.args, "force", False)
            and (refusal := holders.refusal(ctx.home.path / "state.db", "prune"))):
        print(refusal)
        return 1

    def commit(store: SessionStore) -> int:
        def apply(conn: sqlite3.Connection) -> retention.Removed:
            if reason := profile.problem():
                raise DeleteRefused(reason)
            return retention.apply(conn, criteria, policy, plan.reviewed, time.time(),
                                   busy=maintenance.busy_checker(ctx.home))

        removed = store.db.write(apply)
        if removed.ids:
            retention.remove_transcripts(profile, store, set(removed.ids))
        if not isinstance(policy, retention.Archive):
            # main fires `on_session_delete` once the prune commits; an archive hides rows and ends nothing here
            # (the SDK's `session.end` has no archive reason, and an archived session ended before).
            for ident in removed.ids:
                notify_session_end(ctx.home, ctx.environ, ident, "deleted")
        return report(len(removed.ids), removed.routes, removed.skipped)

    return _with_store(ctx, action, commit)
