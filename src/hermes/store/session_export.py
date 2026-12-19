"""The export record of one stored session (`main`'s `to_legacy_export_dict`): the session row's columns in table
order (prompt text resolved), the markers a fork or reset carries in `model_config`, its stored message rows in id
order with their visibility flags, and `timings`, the gaps between message timestamps. What `hermes sessions export`
writes as a JSONL line and `/save json` as a file. Garbage in one cell (a text timestamp, broken JSON) stays in that
cell's value: it never aborts the export.
"""

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from itertools import pairwise

from hermes.store.session_dump import SessionDump

DEFAULT_MAX_MESSAGES = 20_000   # `sessions.max_export_messages` when unset: a JSON record is built in memory


class TooLarge(ValueError):
    """A JSON export refused: the session has more stored messages than `sessions.max_export_messages`
    (`main`'s `ExportTooLarge`, its words)."""

    def __init__(self, session: object, limit: int) -> None:
        super().__init__(f"Session '{session}' has more than {limit:,} exportable messages; the JSON/JSONL backup is"
                         " built in memory and capped per session. Use the dashboard Sessions page's streaming Export"
                         " action, or set sessions.max_export_messages: 0 in config.yaml to disable the guard.")


def export_limit(value: object) -> int:
    """`sessions.max_export_messages` as set (0 turns the guard off); the default when unset, unreadable or
    negative."""
    if not isinstance(value, (int, float, str)):
        return DEFAULT_MAX_MESSAGES
    try:
        limit = int(value)
    except (ValueError, OverflowError):
        return DEFAULT_MAX_MESSAGES
    return limit if limit >= 0 else DEFAULT_MAX_MESSAGES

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
_INVALID = object()


# --- the record ---------------------------------------------------------------------------------

# One exported object: a session's record, a message row, the timings. Cell values are what the store holds
# (text, numbers, blobs, parsed JSON), written as JSON by the caller.
type Record = dict[str, object]


def record(dump: SessionDump, *, stored_tools: bool) -> Record:
    """One JSONL line's object. A whole-store export carries the stored `tool_names` and the row's
    last activity; a chosen session carries its tools[] text instead (as the original did)."""
    row: Record = {name: dump.row.get(name) for name in COLUMNS}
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


def message(row: Mapping[str, object]) -> Record:
    out: Record = {name: row.get(name) for name in MESSAGE_COLUMNS}
    ident = row["id"]
    if not isinstance(ident, (int, float, str)):
        raise TypeError(f"a message row's id is {type(ident).__name__}")
    out["id"], out["session_id"] = int(ident), str(row["session_id"])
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
    if not isinstance(raw, (str, bytes, bytearray)):
        return fallback
    try:
        return json.loads(raw)
    except ValueError:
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
    if value == "" or not isinstance(value, (int, float, str, bytes, bytearray)):
        return None
    try:
        ts = float(value)
    except ValueError:
        return None
    return ts if EPOCH_WINDOW[0] <= ts <= EPOCH_WINDOW[1] else None


def timings(messages: Sequence[Mapping[str, object]]) -> Record:
    """Timing evidence with no text in it: counts, roles, ids and the gaps between timestamps."""
    stamped = [(m, ts) for m in messages if (ts := epoch(m.get("timestamp"))) is not None]
    roles = Counter(str(m.get("role") or "unknown") for m in messages)
    spans = [(a, b, max(0, round((tb - ta) * 1000))) for (a, ta), (b, tb) in pairwise(stamped)]
    gaps: list[object] = [{"from_message_id": a.get("id"), "to_message_id": b.get("id"), "from_role": a.get("role"),
                           "to_role": b.get("role"), "gap_ms": gap} for a, b, gap in spans]
    first, last = (stamped[0][1], stamped[-1][1]) if stamped else (None, None)

    def iso(ts: float | None) -> str | None:
        return None if ts is None else datetime.fromtimestamp(ts, tz=UTC).isoformat()

    return {
        "source": "message_timestamps", "available": bool(stamped), "complete": False,
        "unavailable_reason": None if stamped else "no_timestamped_messages",
        "message_timestamps": {"available": len(stamped), "missing": len(messages) - len(stamped)},
        "first_message_at": iso(first), "last_message_at": iso(last),
        "wall_clock_ms": None if first is None or last is None else max(0, round((last - first) * 1000)),
        "largest_gap_ms": max(gap for _a, _b, gap in spans) if spans else None,
        "role_counts": dict(roles), "tool_result_count": roles.get("tool", 0),
        "tool_calls_emitted": sum(len(c) if isinstance(c, list) else 1 for m in messages if (c := m.get("tool_calls"))),
        "intervals": gaps,
    }
