"""Rough token estimates for pre-flight checks and compression, and their per-message memo.

Pure functions of the message value: CJK/Hangul/Kana codepoints count ~1 token each, everything else
ceil(UTF-8 bytes / 4). Images cost the per-image price learned from provider usage, never their base64
length; opaque replay blobs are priced at their reported count, never by their bytes.

The memo keys a message by an exact value fingerprint (strings by pinned ``id()``), so unchanged history
hits even though the outer dicts are fresh copies every turn. It is bounded by entry count and retained
bytes, least recently used first, and never evicts an entry looked up in the last minute.
"""

from __future__ import annotations

import functools
import json
import re
import sys
import threading
import time
from collections import OrderedDict
from types import SimpleNamespace
from typing import Any


@functools.cache
def _deps() -> SimpleNamespace:
    """The message-shape helpers, imported on first estimate (they pull in the persistence layer)."""
    from agent.message_metadata import PERSISTENCE_ONLY_MESSAGE_FIELDS, unpriced_replay_fields, without_persistence_fields
    from agent.replayed_reasoning import codex_reasoning_replay_tokens, strip_opaque_replay_items
    from session_rules.turns import _IMAGE_PART_TYPES

    return SimpleNamespace(persistence_only=PERSISTENCE_ONLY_MESSAGE_FIELDS, unpriced=unpriced_replay_fields,
                           without_persistence=without_persistence_fields, replay_tokens=codex_reasoning_replay_tokens,
                           strip_opaque=strip_opaque_replay_items, image_types=_IMAGE_PART_TYPES)


# fingerprint -> (pins, text tokens, image count). Order is recency: a hit moves its entry to the end, and an
# OrderedDict evicts from the front in O(1) where a plain dict rescans its deleted slots on every eviction.
_MSG_TOKENS_CACHE: OrderedDict[Any, tuple[MemoPins, int, int]] = OrderedDict()
_MSG_TOKENS_CACHE_MAX = 4096
_MSG_TOKENS_CACHE_MAX_BYTES = 16 * 1024 * 1024
# Measured on real histories: the fingerprint tuple, its id int and the pin slot cost ~120 B per string leaf.
_LEAF_OVERHEAD_BYTES = 120
# An entry looked up this recently is never evicted (see module docstring).
_ACTIVE_WINDOW_S = 60.0
_clock = time.monotonic
_lock = threading.Lock()
_retained_bytes = 0


class MemoPins(list):
    """An entry's pinned strings, stamped with the clock time of the entry's last lookup."""

    __slots__ = ("touched",)


def lookup_message_tokens(key: Any) -> tuple[MemoPins, int, int] | None:
    """Return the entry for ``key`` (or None), marking it most recently used.

    The stamp and reorder share eviction's lock: a hit landing between the evictor's idle check of the
    oldest entry and its pop would otherwise move that entry to the end, so the pop took a different,
    active one."""
    with _lock:
        entry = _MSG_TOKENS_CACHE.get(key)
        if entry is not None:
            entry[0].touched = _clock()
            _MSG_TOKENS_CACHE.move_to_end(key)
    return entry


def _entry_bytes(entry: tuple[MemoPins, int, int]) -> int:
    pins = entry[0]
    return sum(map(sys.getsizeof, pins)) + _LEAF_OVERHEAD_BYTES * len(pins)


def remember_message_tokens(key: Any, entry: tuple[MemoPins, int, int]) -> None:
    """Insert ``entry`` as most recent, then evict least-recently-used entries past either bound, stopping at
    the first one looked up inside the active window (everything after it is more recent)."""
    global _retained_bytes
    size = _entry_bytes(entry)
    if size > _MSG_TOKENS_CACHE_MAX_BYTES:
        return  # one message larger than the whole budget is recomputed, never allowed to flush the memo
    cache = _MSG_TOKENS_CACHE
    now = _clock()
    entry[0].touched = now
    idle_before = now - _ACTIVE_WINDOW_S
    with _lock:
        if not cache:  # an emptied memo (tests clear it) restarts the count
            _retained_bytes = 0
        previous = cache.pop(key, None)
        if previous is not None:
            _retained_bytes -= _entry_bytes(previous)
        cache[key] = entry
        _retained_bytes += size
        while len(cache) > 1 and (len(cache) > _MSG_TOKENS_CACHE_MAX or _retained_bytes > _MSG_TOKENS_CACHE_MAX_BYTES):
            if next(iter(cache.values()))[0].touched >= idle_before:
                break
            _retained_bytes -= _entry_bytes(cache.popitem(last=False)[1])


def retained_bytes() -> int:
    """Current retained-bytes estimate of the memo (what the budget is compared against)."""
    return _retained_bytes


def _long_string_ids(messages: Any) -> set[int]:
    ids: set[int] = set()
    stack = [messages]
    while stack:
        value = stack.pop()
        if type(value) is dict:
            stack.extend(value.values())
        elif type(value) is list or type(value) is tuple:
            stack.extend(value)
        elif type(value) is str and len(value) > 64:  # short values ("assistant", tool names) are shared
            ids.add(id(value))
    return ids


def forget_message_token_memo(messages: Any, *, keep: Any = None) -> int:
    """Evict memo entries pinning any long string value of ``messages`` that ``keep`` does not also hold;
    return how many.

    Eviction never changes an estimate: a later lookup recomputes the same value.
    """
    global _retained_bytes
    owned = _long_string_ids(messages)
    if owned and keep is not None:
        owned -= _long_string_ids(keep)
    if not owned:
        return 0
    with _lock:
        stale = [key for key, (pins, _text, _images) in list(_MSG_TOKENS_CACHE.items())
                 if any(id(pin) in owned for pin in pins)]
        for key in stale:
            _retained_bytes -= _entry_bytes(_MSG_TOKENS_CACHE.pop(key))
    return len(stale)


# CJK/Hangul/Kana codepoints (~1 token each), counted in one C-level regex pass: Hangul
# Jamo (+Ext-A), CJK radicals/ideographs (+compat), Hangul syllables, fullwidth/halfwidth.
# Rough chars-per-token ratio for ASCII text; the single source for every "N tokens ≈ N*4 chars"
# budget conversion (context files, tool-output budgets, whisper prompt cap, compressor metadata).
CHARS_PER_TOKEN = 4

_CJK_DENSE_RE = re.compile("[\u1100-\u11ff\u2e80-\u9fff\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")


def _is_cjk_token_dense_char(ch: str) -> bool:
    return _CJK_DENSE_RE.fullmatch(ch) is not None


def estimate_tokens_rough(text: str) -> int:
    """Rough token estimate: CJK/Hangul/Kana codepoints ~1 token each; everything else ceil(UTF-8 bytes/4).
    Ceiling keeps short texts from estimating 0. Runs on every preflight walk, so all-ASCII stays O(1).

    Byte-counting (not chars) is the corrective for non-CJK, non-ASCII text: Cyrillic/Greek/Arabic are 2
    bytes/char so count ~chars/2, matching real BPE cost (~2-3 chars/token) where chars/4 under-counted
    ~2x and let sessions ride the provider ceiling below the compaction threshold. Calibrated vs
    cl100k/o200k/Qwen2.5 (estimate/real): Russian 0.67->1.24, Arabic 0.53->0.96, Hindi 0.34->0.90,
    Greek 0.37->0.68; accented Latin barely moves (French 1.02->1.03). errors="replace": lone surrogates
    (routine in tool output; see message_sanitization) must not turn an estimate into a raise."""
    if not text:
        return 0
    text = str(text)
    if text.isascii():  # flag check on CPython; ASCII cannot contain token-dense CJK
        return (len(text) + 3) // CHARS_PER_TOKEN
    stripped = _CJK_DENSE_RE.sub("", text)
    dense = len(text) - len(stripped)
    return dense + ((len(stripped.encode("utf-8", "replace")) + 3) // CHARS_PER_TOKEN)


def estimate_messages_tokens_rough(messages: list[dict[str, Any]], *, charge_stale_thinking: bool = True) -> int:
    """Rough token estimate for a message list (pre-flight only). Images cost the per-image price
    learned from provider usage (``agent.image_token_cost``; flat default before calibration)
    rather than their base64 length. ``charge_stale_thinking=False`` mirrors the tail-budget
    walk (``context_compressor._estimate_msg_budget_tokens``): on non-echo routes stale reasoning
    rides the wire only for the NEWEST assistant turn, so excluding it keeps the compaction TRIGGER
    in the same size class as the walk — otherwise reasoning-heavy sessions fire preflight forever."""
    from agent.image_token_cost import current_image_token_cost

    image_cost = current_image_token_cost()
    if not charge_stale_thinking:
        messages = _strip_stale_thinking_for_estimate(messages)
    return sum(_estimate_message_tokens_cached(msg, image_cost) for msg in messages)


def estimate_native_anthropic_messages_tokens_rough(messages: list[dict[str, Any]]) -> int:
    """Estimate native Anthropic messages with replayed thinking charged exactly once (at its billed size)."""
    from agent.message_sanitization import native_anthropic_accounting_projection

    projected, replayed_thinking = native_anthropic_accounting_projection(messages)
    return estimate_messages_tokens_rough(projected) + sum(replayed_thinking)


def estimate_native_anthropic_request_tokens_rough(
    messages: list[dict[str, Any]], *, system_prompt: str = "",
    tools: list[dict[str, Any]] | None = None,
) -> int:
    """Request estimate for native Anthropic; opaque replay bytes never enter text accounting."""
    from agent.message_sanitization import native_anthropic_accounting_projection

    projected, replayed_thinking = native_anthropic_accounting_projection(messages)
    return estimate_request_tokens_rough(projected, system_prompt=system_prompt, tools=tools) + sum(replayed_thinking)


# Thinking-text keys replayed for at most the newest assistant turn on non-echo routes — must stay
# in lockstep with ``context_compressor._NEWEST_TURN_ONLY_BUDGET_KEYS``.
_STALE_THINKING_ESTIMATE_KEYS = ("reasoning", "reasoning_content")


def _strip_stale_thinking_for_estimate(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy of ``messages`` with stale thinking keys removed (newest kept). Shallow stripped copies
    share the original value objects, so the per-message memo still hits for the stripped shape."""
    def _is_assistant(m: Any) -> bool:
        return isinstance(m, dict) and m.get("role") == "assistant"
    newest = next((i for i in range(len(messages) - 1, -1, -1) if _is_assistant(messages[i])), -1)
    return [
        {k: v for k, v in m.items() if k not in _STALE_THINKING_ESTIMATE_KEYS}
        if i != newest and _is_assistant(m) and any(m.get(k) for k in _STALE_THINKING_ESTIMATE_KEYS) else m
        for i, m in enumerate(messages)
    ]


# Per-message token-estimate memo keyed by an exact value fingerprint: strings by ``id()`` AND
# pinned (strong ref in the entry, so the id can't be reused and immutability makes id-equality
# value-equality); numbers/bools/None by value; dicts/lists structurally in key order (``str(shadow)``
# depends on it); any other type aborts the memo. api_messages shallow-copies dicts but shares the strings.
# ``estimate_messages_tokens_rough`` is called on the full history every loop iteration (conversation_loop
# preflight), repeatedly during compaction telemetry, and inside an O(n^2) shrink loop in moa_loop. The
# per-message helpers are pure functions of the message's value, so a memo keyed on a fingerprint that
# uniquely determines the value is exactly equivalent. Fingerprint design (soundness argument): While the
# entry lives, that id cannot be reused by another object, so id-equality implies object-equality — strings
# are immutable, so value-equality too (no #50372-style aliasing). Equal fingerprints therefore imply
# deep-equal messages built from identical immutable leaves ⇒ identical ``str(shadow)`` bytes ⇒ identical
# estimate. Because the api_messages build shallow-copies history dicts each iteration, the copies share the
# same content strings — so unchanged history messages hit the memo even though the outer dicts are fresh
# objects every turn. Storage, LRU + retained-bytes bounds and release live in ``model_metadata_token_memo``.


def _msg_fingerprint(value: Any, pins: list) -> Any:
    if value is None or value is True or value is False:
        return value
    t = type(value)
    if t is str:
        pins.append(value)
        return ("s", id(value))
    if t is int or t is float:
        return ("n", t.__name__, value)
    if t is dict:
        return ("d", tuple((_msg_fingerprint(k, pins), _msg_fingerprint(v, pins)) for k, v in value.items()))
    if t is list or t is tuple:
        return ("l" if t is list else "t", tuple(_msg_fingerprint(v, pins) for v in value))
    raise ValueError("unfingerprintable message value")


def _estimate_message_tokens_cached(msg: Any, image_cost: int) -> int:
    """Text tokens + images x ``image_cost``; the memo holds text and image COUNT so a recalibrated
    per-image price re-prices cached rows without invalidating them."""
    def _compute() -> tuple[int, int]:
        return _estimate_message_tokens_without_images(msg), _count_image_tokens(msg, 1)
    replay = _deps().replay_tokens(msg)  # stamp lives in display_metadata, outside the memo key
    try:
        pins = MemoPins()
        # Persistence-only fields (identity, timestamps, display metadata) never reach the estimate: keep them
        # out of the key so stamping them neither costs a walk nor misses the memo.
        key = _msg_fingerprint(
            _deps().without_persistence(msg) if type(msg) is dict else msg, pins)
        cached = lookup_message_tokens(key)
    except Exception:
        text, images = _compute()
        return text + images * image_cost + replay
    if cached is not None:
        return cached[1] + cached[2] * image_cost + replay
    text, images = _compute()
    remember_message_tokens(key, (pins, text, images))
    return text + images * image_cost + replay


def _count_parts(parts: Any, types: set) -> int:
    return sum(1 for part in parts if isinstance(part, dict) and part.get("type") in types) if isinstance(parts, list) else 0


def _count_image_tokens(msg: dict[str, Any], cost_per_image: int) -> int:
    """Count image-like content parts in a message; return their token cost."""
    if not isinstance(msg, dict):
        return 0
    content = msg.get("content")
    image_types = _deps().image_types
    count = _count_parts(content, image_types)
    count += _count_parts(msg.get("_anthropic_content_blocks"), {"image"})
    # Multimodal tool results that haven't been converted yet.
    if isinstance(content, dict) and content.get("_multimodal"):
        count += _count_parts(content.get("content"), {"image", "image_url"})
    # Responses ``function_call_output`` items carry converted tool-result
    # parts under ``output`` (the converter moves chat ``content`` there).
    count += _count_parts(msg.get("output"), image_types)
    return count * cost_per_image


def _wire_message_shadow(msg: dict[str, Any]) -> dict[str, Any]:
    """Shadow of a message holding only what the provider actually receives.
    * ``api_content`` SUBSTITUTES ``content`` (mirrors ``turn_context.substitute_api_content`` exactly):
      only a non-empty STRING sidecar on a user/assistant row displaces content; substituting any
      other shape would UNDERcount — the dangerous direction.
    * Base64 images become a placeholder; ``_count_image_tokens`` charges them flat.
    * ``reasoning`` never ships as-is (request builds pop it after optionally promoting it into
      ``reasoning_content``); counting both inflated estimates up to +53%.
    * Opaque provider blobs (``encrypted_content`` on codex reasoning / compaction items) are
      ciphertext, never priced by bytes (a native compaction checkpoint alone can be 5M chars,
      #100611); replayed reasoning is priced at its provider-reported count by
      ``replayed_reasoning.codex_reasoning_replay_tokens``."""
    sidecar = msg.get("api_content")
    sidecar_wins = isinstance(sidecar, str) and bool(sidecar) and msg.get("role") in ("user", "assistant")
    drop_reasoning_dup = isinstance(_rc := msg.get("reasoning_content"), str) and bool(_rc.strip())
    deps = _deps()
    unpriced, persistence_only, image_types = deps.unpriced(), deps.persistence_only, deps.image_types
    shadow: dict[str, Any] = {}
    for k, v in msg.items():
        if k in unpriced or k in persistence_only or (k == "reasoning" and drop_reasoning_dup):
            continue
        if k == "api_content":
            if sidecar_wins:
                shadow["content"] = v
        elif k == "content" and sidecar_wins:
            continue
        elif k == "content" and isinstance(v, list):
            shadow[k] = [
                {"type": part.get("type"), "image": "[stripped]"}
                if isinstance(part, dict) and part.get("type") in image_types
                else part
                for part in v
            ]
        elif k == "content" and isinstance(v, dict) and v.get("_multimodal"):
            shadow[k] = v.get("text_summary", "")
        elif k == "output" and isinstance(v, list):
            # Responses ``function_call_output`` output parts: strip the image
            # payload like the ``content`` branch above so encoded bytes are
            # priced by the flat per-image model, never as text.
            shadow[k] = [
                {"type": part.get("type"), "image": "[stripped]"}
                if isinstance(part, dict) and part.get("type") in image_types
                else part
                for part in v
            ]
        elif k == "codex_reasoning_items":
            shadow[k] = deps.strip_opaque(v)
        elif k == "encrypted_content":  # a Responses reasoning/compaction item passed as a row
            shadow[k] = ""
        else:
            shadow[k] = v
    return shadow


def _estimate_message_tokens_without_images(msg: dict[str, Any]) -> int:
    """Token estimate for a message shadow with image payloads stripped."""
    return estimate_tokens_rough(str(_wire_message_shadow(msg) if isinstance(msg, dict) else msg))


def estimate_request_tokens_rough(
    messages: list[dict[str, Any]], *, system_prompt: str = "", tools: list[dict[str, Any]] | None = None, charge_stale_thinking: bool = True,
) -> int:
    """Rough token estimate for a full request: system prompt + messages + tool schemas (50+ tools
    add 20-30K on their own). ``charge_stale_thinking`` is forwarded — pass False when the route
    provably strips stale thinking (``message_sanitization.stale_thinking_reaches_wire``)."""
    total = estimate_tokens_rough(system_prompt) if system_prompt else 0
    if messages:
        # Positional call: test seams and plugin engines monkeypatch estimate_messages_tokens_rough with (messages)-only signatures.
        total += estimate_messages_tokens_rough(messages) if charge_stale_thinking else estimate_messages_tokens_rough(messages, charge_stale_thinking=False)
    if tools:
        total += _estimate_tools_tokens_rough(tools)
    return total


# Keyed by ``id(tools)``; bounded, oldest-first eviction. Repeated ``str(tools)`` on
# large schemas stalls GUI event loops under GIL pressure.
_TOOLS_TOKENS_CACHE: dict[int, tuple[int, str, str, int]] = {}
_TOOLS_TOKENS_CACHE_MAX = 256


def _tool_name_for_cache(tool: Any) -> str:
    if not isinstance(tool, dict):
        return ""
    fn = tool.get("function")
    name = fn.get("name") if isinstance(fn, dict) else None
    name = name if isinstance(name, str) else tool.get("name")
    return name if isinstance(name, str) else ""


def _estimate_tools_tokens_rough(tools: list[dict[str, Any]]) -> int:
    if not tools:
        return 0
    key = id(tools)
    signature = (len(tools), _tool_name_for_cache(tools[0]), _tool_name_for_cache(tools[-1]))
    cached = _TOOLS_TOKENS_CACHE.get(key)
    if cached is not None and cached[:3] == signature:
        return cached[3]
    # Sum the major schema fields (descriptions + parameters dominate).
    total_chars = 0
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function")
        src = fn if isinstance(fn, dict) else tool
        params = src.get("parameters") or {}
        total_chars += sum(len(v) for v in (src.get("name") or "", src.get("description") or "") if isinstance(v, str))
        try:  # JSON is closer to wire size than repr()
            total_chars += len(json.dumps(params, ensure_ascii=False, separators=(",", ":")))
        except Exception:
            total_chars += len(str(params))
    tokens = (total_chars + 3) // 4
    if len(_TOOLS_TOKENS_CACHE) >= _TOOLS_TOKENS_CACHE_MAX:
        _TOOLS_TOKENS_CACHE.pop(next(iter(_TOOLS_TOKENS_CACHE)), None)
    _TOOLS_TOKENS_CACHE[key] = (*signature, tokens)
    return tokens
