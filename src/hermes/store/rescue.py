"""A live session's rows when its `state.db` was replaced under it (`main`'s `session_rescue.py`).

A backup restored, an import or a desktop reset swaps `state.db` while a process still holds the old file: every
row it writes then lands in a file nobody reads again. Those rows go instead to `<home>/sessions/<id>.jsonl`, one
JSON object per row in `main`'s key order, beside the store, where the user (or `main`) finds them.
"""

import json
from collections.abc import Sequence
from pathlib import Path

from hermes.core.home import make_dir
from hermes.core.ids import SessionId
from hermes.store.records import MessageRecord

# `main`'s divert wire order (`agent/session_persistence.py`, the persisted row).
_REASONING = ("reasoning", "reasoning_content", "reasoning_details", "codex_reasoning_items", "codex_message_items")


def path(sessions: Path, session_id: SessionId) -> Path:
    return sessions / f"{session_id}.jsonl"


def row(message: MessageRecord) -> dict[str, object]:
    """*message* as `main` diverts a row."""
    reasoning: dict[str, object] = {"reasoning": message.reasoning, "reasoning_content": message.reasoning_content,
                                    "reasoning_details": list(message.reasoning_details) or None,
                                    "codex_reasoning_items": None, "codex_message_items": None}
    return {
        "role": message.role, "content": message.content, "tool_name": message.tool_name,
        "tool_calls": [dict(call) for call in message.tool_calls] or None, "tool_call_id": message.tool_call_id,
        "effect_disposition": None, "token_count": message.token_count, "finish_reason": message.finish_reason,
        **{key: reasoning[key] for key in _REASONING},
        "_compressed_summary": message.summary, "timestamp": message.timestamp, "api_content": message.api_content,
        "display_kind": message.display_kind, "display_metadata": message.display_metadata,
        "platform_message_id": None, "observed": False, "message_uid": message.uid,
    }


def divert(sessions: Path, session_id: SessionId, messages: Sequence[MessageRecord]) -> Path | None:
    """Append *messages* to the session's rescue file; its path, or None when there is nothing to write."""
    if not session_id or not messages:
        return None
    make_dir(str(sessions), parents=True)
    target = path(sessions, session_id)
    with target.open("a", encoding="utf-8") as handle:
        for message in messages:
            handle.write(json.dumps(row(message), ensure_ascii=False, default=str) + "\n")
    return target
