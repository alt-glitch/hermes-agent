"""`hermes sessions archive`: hide every ended conversation a selection matches, after showing them.

The selection is the export's flags (`filters`), at least one of them: archiving every ended session at once is
refused. Pinned rows are spared (and counted), open rows are left out unless `--include-open` (and counted). The
matches are listed oldest activity first with the span they cover, then confirmed unless `--yes`; `--dry-run`
lists them and changes nothing.
"""

from hermes.cli.commands.sessions import filters
from hermes.cli.commands.sessions.access import confirm, dim, plugin_hooks, with_store
from hermes.cli.context import Context, NotBuilt
from hermes.cli.table.sessions import SessionsArchive
from hermes.store.bulk import Bulk, Candidate, archive, candidates, open_matches, pinned_matches
from hermes.store.sessions import SessionStore

SHOWN = 15  # rows listed before a confirmation (a dry run lists every row)


def archive_sessions(ctx: Context[SessionsArchive]) -> int:
    args = ctx.args
    blocker = plugin_hooks(ctx)
    if blocker:
        raise NotBuilt(f"hermes sessions archive of {blocker}")
    try:
        match = filters.parse(args)
    except ValueError as error:
        print(f"Error: {error}")
        return 1
    if not filters.selects_something(match):
        print("Refusing to archive every ended session: pass at least one "
              "filter (e.g. --newer-than 5h, --source cli, --title codex).")
        return 1
    bulk = Bulk(match, archived=False, tips_only=True, include_open=args.include_open)
    described = filters.describe(match)

    def act(store: SessionStore) -> int:
        spared = store.db.read(lambda conn: pinned_matches(conn, bulk))
        if spared:
            print(f"Note: {spared} pinned session{'' if spared == 1 else 's'} also match these filters but will NOT"
                  " be archived (pin is a keep flag). Unpin first with `hermes sessions unpin <id>` to include them.")
        found = store.db.read(lambda conn: candidates(conn, bulk))
        still_open = store.db.read(lambda conn: open_matches(conn, bulk))
        if still_open:
            print(f"Note: {still_open} matching session{'' if still_open == 1 else 's'} still open — skipped because"
                  " archive defaults to ended sessions. Use --include-open to archive them too.")
        if not found:
            print(f"No sessions match ({described}).")
            return 0
        span = (f"oldest activity {filters.format_epoch(found[0].last_active)}, "
                f"newest activity {filters.format_epoch(found[-1].last_active)}")
        if args.dry_run or not args.yes:
            show(found, f"{described}; {span}", args.dry_run, ctx)
            if args.dry_run:
                print("Dry run — nothing archived.")
                return 0
            refused = confirm(f"Archive these {len(found)} session(s) ({span})? [y/N] ")
            if refused is not None:
                return refused
        store.db.write(lambda conn: [archive(conn, row.id) for row in found])
        print(f"Archived {len(found)} session(s). They're hidden from listings "
              "but fully recoverable (nothing was deleted).")
        return 0

    return with_store(ctx, "archive", act)


def show(found: list[Candidate], described: str, every: bool, ctx: Context[object]) -> None:
    shown = found if every else found[:SHOWN]
    print(f"{len(found)} session(s) match ({described}):")
    for row in shown:
        model = (row.model or "-").split("/")[-1][:24]
        print(f"  {row.id}  {filters.format_epoch(row.last_active):<17} {row.source:<10} {model:<24} "
              f"{row.message_count:>4} msgs  {row.title[:36]}")
    if len(found) > len(shown):
        print(dim(f"  … {len(found) - len(shown)} more", ctx.environ))
