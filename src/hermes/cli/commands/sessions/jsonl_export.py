"""`hermes sessions export --format jsonl`: sessions as a JSONL backup, one session per line.

The record is a file format users keep and import (`hermes.store.session_export.record`, shared with `/save
json`); garbage in one cell never aborts the export of its session or of the others.
"""

import json
import os
import sys
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt
from hermes.store.session_export import record

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsExport
    from hermes.store.session_dump import SessionMatch
    from hermes.store.sessions import SessionReader

DEFAULT_MAX_MESSAGES = 20_000
BARE_LIMIT = 100_000


# --- the command --------------------------------------------------------------------------------

def refuse_unbuilt(args: Any) -> None:
    """The forms this build does not write yet, refused before anything is read or written."""
    if args.format != "jsonl":
        raise NotBuilt(f"hermes sessions export --format {args.format}")
    if getattr(args, "only", None):
        raise NotBuilt("hermes sessions export --only")
    if getattr(args, "redact", False):
        raise NotBuilt("hermes sessions export --redact")


def run(ctx: Context[SessionsExport], reader: SessionReader) -> int:
    from hermes.cli.commands.sessions import filters as filters

    args = ctx.args
    match: SessionMatch | None = None
    if filters.any_given(args):
        try:
            match = filters.parse(args)
        except ValueError as error:
            print(f"Error: {error}")
            return 1
    if args.session_id and not reader.resolve_id(args.session_id):
        return _not_found(args.session_id)
    if not args.output:
        print("JSONL export requires an output path (use - for stdout).")
        return 1
    chosen = _choose(ctx, reader, match)
    if isinstance(chosen, int):
        return chosen
    if chosen is None:
        return 0
    records = []
    for sid in chosen:
        dump = reader.dump(sid)
        if dump is not None:
            records.append(record(dump, stored_tools=not args.session_id and match is None))
    if args.session_id and not records:
        return _not_found(args.session_id)
    return _write(args, records)


def _choose(ctx: Context[SessionsExport], reader: SessionReader, match: SessionMatch | None) -> list[str] | int | None:
    """The ids to export, oldest-active first for a selection; None after a dry run; an exit code
    after saying why not."""
    from hermes.cli.commands.sessions import filters as filters

    args = ctx.args
    ids: list[str] | None
    if args.session_id:
        ids = [reader.resolve_id(args.session_id) or ""]
    elif match is not None:
        found = reader.matching(match)
        if args.dry_run:
            _preview(found, filters.describe(match), ctx)
            return None
        ids = [sid for sid, _ in found]
    else:
        if args.dry_run:
            print("--dry-run requires at least one filter.")
            return 1
        ids = None
    cap = max_messages(ctx)
    ids = reader.recent_ids(BARE_LIMIT) if ids is None else ids
    for sid in ids if cap else ():
        if reader.message_rows(sid, cap + 1) > cap:  # each record is built in memory
            print(f"Error: Session '{sid}' has more than {cap:,} exportable messages; the JSON/JSONL backup is"
                  " built in memory and capped per session. Use the dashboard Sessions page's streaming Export"
                  " action, or set sessions.max_export_messages: 0 in config.yaml to disable the guard.")
            return 1
    return ids


def _preview(found: list[tuple[str, object]], described: str, ctx: Context[SessionsExport]) -> None:
    from hermes.cli.commands.sessions import _dim

    print(f"Would export {len(found)} session(s) ({described}).")
    for sid, source in found[:100]:
        print(f"  {sid}  {source or ''}")
    if len(found) > 100:
        print(_dim(f"  … {len(found) - 100} more", ctx.environ))


def max_messages(ctx: Context[SessionsExport]) -> int:
    """`sessions.max_export_messages` (0 turns the guard off); the default when unset or unreadable."""
    if ctx.ignores_user_config:
        return DEFAULT_MAX_MESSAGES
    from hermes.core.config.store import ConfigStore

    try:
        value = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get).get("sessions.max_export_messages")
        limit = DEFAULT_MAX_MESSAGES if value is None else int(value)
    except Exception:  # any unreadable setting means the default guard
        return DEFAULT_MAX_MESSAGES
    return limit if limit >= 0 else DEFAULT_MAX_MESSAGES


def default_name(session_id: object) -> str:
    safe = "".join(ch for ch in str(session_id) if ch.isalnum() or ch in "-_") or "session"
    return f"hermes_session_{safe}.jsonl"


def render(records: list[dict[str, Any]]) -> str:
    """The JSONL text: one record per line, non-ASCII kept as is."""
    return "".join(json.dumps(r, ensure_ascii=False, default=_blob) + "\n" for r in records)


def _write(args: Any, records: list[dict[str, Any]]) -> int:
    text = render(records)
    if args.output == "-":
        sys.stdout.write(text)
        return 0
    target = str(args.output)
    try:
        if target.endswith(("/", os.sep)) or os.path.isdir(target):
            os.makedirs(target, exist_ok=True)
            target = os.path.join(target, default_name(records[0]["id"]) if len(records) == 1
                                  else "hermes_sessions.jsonl")
        with open(target, "w", encoding="utf-8") as out:
            out.write(text)
    except (OSError, ValueError) as error:
        print(f"Error: could not write {target}: {getattr(error, 'strerror', None) or error}")
        return 1
    print(f"Exported {len(records)} {'session' if args.session_id else 'sessions'} to {target}")
    return 0


def _blob(value: object) -> str:
    """A BLOB in a text column: its bytes as UTF-8 text, undecodable bytes replaced."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def _not_found(session_id: str) -> int:
    print(f"No session '{session_id}'. Run: hermes sessions list to find the id.")
    return 1
