"""`hermes sessions export --format jsonl`: sessions as a JSONL backup, one session per line.

The record is a file format users keep and import: the session row's columns in table order
(prompt text resolved), the markers a fork or reset carries in `model_config`, every stored
message row in id order with its visibility flags, and `timings`, the gaps between message
timestamps. Garbage in one cell (a text timestamp, broken JSON) stays in that cell's value: it
never aborts the export of its session or of the others.
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsExport
    from hermes.store.session_dump import SessionDump, SessionMatch
    from hermes.store.sessions import SessionReader

# The `sessions` columns a backup carries, in table order (the lineage columns are derived).
COLUMNS = (
    "id", "runtime_revision", "runtime_generation", "source", "created_source", "user_id", "session_key", "chat_id",
    "chat_type", "thread_id", "display_name", "origin_json", "expiry_finalized", "model", "model_config",
    "system_prompt", "system_prompt_hash", "parent_session_id", "started_at", "ended_at", "end_reason",
    "message_count", "tool_call_count", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "reasoning_tokens", "cwd", "git_branch", "git_repo_root", "git_metadata_generation", "billing_provider",
    "billing_base_url", "billing_mode", "estimated_cost_usd", "actual_cost_usd", "cost_status", "cost_source",
    "pricing_version", "title", "title_source", "last_activity_at", "last_activity_description",
    "last_activity_provenance", "api_call_count", "handoff_state", "handoff_platform", "handoff_error",
    "compression_failure_cooldown_until", "compression_failure_error", "compression_fallback_streak",
    "compression_ineffective_count", "compression_recovery_deadline", "compression_overload_streak", "profile_name",
    "transport_profile", "rewind_count", "archived", "auto_archived", "pinned", "hidden", "last_read_at",
    "tool_names", "transcript_revision", "prompt_cache_clock", "project_id",
)
# The `messages` columns of a record, in table order (display ordering columns are derived).
MESSAGE_COLUMNS = (
    "id", "session_id", "role", "content", "tool_call_id", "tool_calls", "tool_name", "effect_disposition",
    "timestamp", "token_count", "finish_reason", "reasoning", "reasoning_content", "reasoning_details",
    "codex_reasoning_items", "codex_message_items", "platform_message_id", "observed", "active", "compacted",
    "api_content", "display_kind", "display_metadata", "message_uid", "absorbed_message_uids", "tool_call_uids",
    "tool_call_uid",
)
CONTENT_JSON_PREFIX = "\x00json:"  # structured content (a list of parts) is stored as JSON behind this
EPOCH_WINDOW = (0.0, 4_200_000_000.0)
DEFAULT_MAX_MESSAGES = 20_000
BARE_LIMIT = 100_000
_INVALID = object()


# --- the record ---------------------------------------------------------------------------------

def record(dump: SessionDump, *, stored_tools: bool) -> dict[str, Any]:
    """One JSONL line's object. A whole-store export carries the stored `tool_names` and the row's
    last activity; a chosen session carries its tools[] text instead (as the original did)."""
    row = {name: dump.row.get(name) for name in COLUMNS}
    row["system_prompt"] = dump.prompt
    if not stored_tools:
        row["tool_names"] = dump.tools
    if stored_tools and dump.last_active is not None:
        row["last_active"] = dump.last_active
    for key, value in _fork_markers(dump.row.get("model_config")):
        row[key] = value
    messages = [message(m) for m in dump.messages]
    return {**row, "messages": messages, "timings": timings(messages)}


def _fork_markers(raw: object) -> list[tuple[str, str]]:
    """`_reset_from` and `_branched_from` named in `model_config`, when it is a JSON object."""
    try:
        config = json.loads(raw) if isinstance(raw, str) and raw else None
    except ValueError:
        return []
    if not isinstance(config, dict):
        return []
    found = [(key, config.get(key)) for key in ("_reset_from", "_branched_from")]
    return [(key, value.strip()) for key, value in found if isinstance(value, str) and value.strip()]


def message(row: dict[str, object]) -> dict[str, Any]:
    out: dict[str, Any] = {name: row.get(name) for name in MESSAGE_COLUMNS}
    out["id"], out["session_id"] = int(row["id"]), str(row["session_id"])  # ty: ignore[invalid-argument-type]
    out["content"] = _content(row.get("content"))
    calls = row.get("tool_calls")
    if calls:
        out["tool_calls"] = _json_or(calls, [])
    out["observed"] = 1 if row.get("observed") else 0
    # A row is live, archived by compaction, or rewound; live wins over a stray compacted flag.
    out["active"], out["compacted"] = (1, 0) if row.get("active") else (0, 1) if row.get("compacted") else (0, 0)
    out["display_metadata"] = _metadata(row.get("display_metadata"))
    if row.get("_compressed_summary"):
        out["_compressed_summary"] = True
    return out


def _json_or(raw: object, fallback: object) -> object:
    try:
        return json.loads(raw)  # ty: ignore[invalid-argument-type]
    except (ValueError, TypeError):
        return fallback


def _content(raw: object) -> object:
    if isinstance(raw, str) and raw.startswith(CONTENT_JSON_PREFIX):
        return _json_or(raw[len(CONTENT_JSON_PREFIX):], raw)
    return raw


def _metadata(raw: object) -> object:
    """An object, or None; rows written before a guard carry a second JSON string layer."""
    value = raw
    for _ in range(2):
        if isinstance(value, str):
            value = _json_or(value, _INVALID)
    return value if isinstance(value, dict) else None


def epoch(value: object) -> float | None:
    """A timestamp cell as epoch seconds, or None when unset or not trustworthy."""
    if value is None or value == "":
        return None
    try:
        ts = float(value)  # ty: ignore[invalid-argument-type]
    except (TypeError, ValueError):
        return None
    return ts if EPOCH_WINDOW[0] <= ts <= EPOCH_WINDOW[1] else None


def timings(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Timing evidence with no text in it: counts, roles, ids and the gaps between timestamps."""
    stamped = [(m, ts) for m in messages if (ts := epoch(m.get("timestamp"))) is not None]
    roles = Counter(str(m.get("role") or "unknown") for m in messages)
    gaps: list[dict[str, Any]] = [
        {"from_message_id": a.get("id"), "to_message_id": b.get("id"), "from_role": a.get("role"),
         "to_role": b.get("role"), "gap_ms": max(0, round((tb - ta) * 1000))} for (a, ta), (b, tb) in pairwise(stamped)]
    first, last = (stamped[0][1], stamped[-1][1]) if stamped else (None, None)

    def iso(ts: float | None) -> str | None:
        return None if ts is None else datetime.fromtimestamp(ts, tz=UTC).isoformat()

    return {
        "source": "message_timestamps", "available": bool(stamped), "complete": False,
        "unavailable_reason": None if stamped else "no_timestamped_messages",
        "message_timestamps": {"available": len(stamped), "missing": len(messages) - len(stamped)},
        "first_message_at": iso(first), "last_message_at": iso(last),
        "wall_clock_ms": None if first is None or last is None else max(0, round((last - first) * 1000)),
        "largest_gap_ms": max(g["gap_ms"] for g in gaps) if gaps else None,
        "role_counts": dict(roles), "tool_result_count": roles.get("tool", 0),
        "tool_calls_emitted": sum(len(c) if isinstance(c, list) else 1 for m in messages if (c := m.get("tool_calls"))),
        "intervals": gaps,
    }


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
    from hermes.cli.commands import _sessions_filters as filters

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
    from hermes.cli.commands import _sessions_filters as filters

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
