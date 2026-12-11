"""`main`'s usage anchor, read on resume: the provider's last reading of a session, kept on its row
(`sessions.model_config._usage_anchor`: prompt and completion tokens, how many rows they priced, and
fingerprints of the last priced row and of the whole priced prefix). Honoured only while the stored rows
still carry that prefix, so a long session resumed in a new process is measured from the provider's own
count and compacted before its first request, as `main` does (`agent/usage_anchor.py`), instead of being
sent whole.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence

from hermes.core.json import JsonObject
from hermes.store import MessageRecord

_KEYS = ("role", "content", "api_content", "tool_call_id", "tool_calls")


def fingerprint(record: MessageRecord) -> str:
    """`main`'s `message_fingerprint` of a stored row: its provider-visible, persisted fields."""
    fields: dict[str, object] = {"role": record.role, "content": record.content, "api_content": record.api_content,
                                 "tool_call_id": record.tool_call_id,
                                 "tool_calls": [dict(c) for c in record.tool_calls] if record.tool_calls else None}
    payload = {k: fields[k] for k in _KEYS if fields[k] is not None}
    raw = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def _prefix(records: Sequence[MessageRecord], count: int) -> str:
    pairs = [(r.role, fingerprint(r)) for r in records[:count]]
    raw = json.dumps(pairs, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def reading(anchor: Mapping[str, object] | None, records: Sequence[MessageRecord]) -> tuple[int, int] | None:
    """`(tokens, rows)` for the gauge: the anchored prompt and completion tokens, and the rows they
    cover (the priced rows and the reply that answered them); None when there is no anchor or the
    stored rows no longer carry the prefix it priced."""
    if anchor is None:
        return None
    prompt, count = _int(anchor.get("prompt_tokens")), _int(anchor.get("base_count"))
    completion = anchor.get("completion_tokens")
    completion = completion if isinstance(completion, int) and not isinstance(completion, bool) else 0
    if not prompt or not count or len(records) < count:
        return None
    last = records[count - 1]
    if last.role != anchor.get("base_last_role") or fingerprint(last) != anchor.get("base_last_fp") \
            or _prefix(records, count) != anchor.get("base_prefix_fp"):
        return None
    covered = count + 1 if len(records) > count and records[count].role == "assistant" else count
    return prompt + max(0, completion), covered


def captured(prompt: int, completion: int, records: Sequence[MessageRecord]) -> JsonObject | None:
    """The anchor `main` keeps for a reading of *records* (written so `main` resuming the session anchors
    too); None without a reading."""
    if prompt <= 0 or not records:
        return None
    last = records[-1]
    return {"prompt_tokens": prompt, "completion_tokens": max(0, completion), "base_count": len(records),
            "base_last_role": last.role, "base_last_fp": fingerprint(last),
            "base_prefix_fp": _prefix(records, len(records))}
