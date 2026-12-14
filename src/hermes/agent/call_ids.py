"""A reply's tool call ids made safe to pair and replay, as `main` makes them (agent/message_sanitization.py, its
call-id policy's one owner): an id this conversation already used, or a sibling's in the same reply, is renamed
`<id>_d<n>` (some providers name every call `call_0`, reply after reply: 0b8fd04bea); a parallel batch of
provider-minted `chatcmpl-tool-` ids becomes `call_<sha12(id)>`; a blank id becomes
`call_<sha12(name:arguments:index)>`. Deterministic, never random: ids are part of the cached prompt prefix, and
an id already stored is never rewritten (the incoming call is renamed instead)."""

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import replace

from hermes.model import ToolCall

_MINTED = ("chatcmpl-tool-",)


def settle(calls: Sequence[ToolCall], taken: Iterable[str]) -> tuple[ToolCall, ...]:
    """*calls* with usable ids; *taken* is every call id already in the conversation."""
    stored = frozenset(taken)
    settled = _unique(calls, set(stored))
    if len(settled) >= 2 and all(call.id.strip().startswith(_MINTED) for call in settled):
        # a digest can equal an id used before: renamed against the stored ids again
        settled = _unique([replace(call, id=_digest(call.id)) for call in settled], set(stored))
    return tuple(replace(call, id=call.id.strip() or _blank(call, index)) for index, call in enumerate(settled))


def _unique(calls: Iterable[ToolCall], seen: set[str]) -> list[ToolCall]:
    out = []
    for call in calls:
        primary, bar, item = call.id.strip().partition("|")
        if not primary:
            out.append(call)
            continue
        if primary in seen:
            fresh = next(f"{primary}_d{n}" for n in range(2, len(seen) + 3) if f"{primary}_d{n}" not in seen)
            seen.add(fresh)
            out.append(replace(call, id=f"{fresh}{bar}{item}"))
            continue
        seen.add(primary)
        out.append(call)
    return out


def _digest(call_id: str) -> str:
    primary, bar, item = call_id.strip().partition("|")
    return f"call_{hashlib.sha256(primary.strip().encode('utf-8', 'surrogatepass')).hexdigest()[:12]}{bar}{item}"


def _blank(call: ToolCall, index: int) -> str:
    seed = f"{call.name}:{call.arguments}:{index}"
    return f"call_{hashlib.sha256(seed.encode('utf-8', errors='replace')).hexdigest()[:12]}"
