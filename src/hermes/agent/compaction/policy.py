"""`compression.*` and the window parsed once, and the token estimators each decision uses."""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from hermes.core.config.store import Config
from hermes.core.scalars import parse_bool, parse_float, parse_int

FALLBACK_CONTEXT_LENGTH = 256_000      # when neither config nor the provider row knows the window
_MIN_CONTEXT = 64_000                  # the trigger never sits below this unless the window is smaller
_SMALL_WINDOW, _SMALL_WINDOW_RATIO = 512_000, 0.75
_MIN_TRIGGER_RATIO = 0.85
_TAIL_FLOOR, _TAIL_CAP, _TAIL_SHARE = 10_000, 25_000, 0.20
_MIN_SUMMARY_TOKENS, _SUMMARY_CEILING = 2_000, 10_000
DEFAULT_IMAGE_COST = 1_500           # tokens per picture until the provider's usage teaches a better price
_IMAGE_PARTS = frozenset({"image", "image_url", "input_image"})
# Replay carriers `main` never prices by their bytes (`agent/message_metadata.py`).
_UNPRICED = frozenset({"reasoning_details", "extra_content", "_anthropic_content_blocks", "bedrock_content_blocks"})
_DENSE = re.compile("[\u1100-\u11ff\u2e80-\u9fff\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")


@cache
def texts() -> Mapping[str, Any]:
    """The product's own wording: the summarizer prompt, the frames around a summary, the stubs."""
    return json.loads((Path(__file__).parent / "texts.json").read_text(encoding="utf-8"))


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    """`compression.*`, `model.context_length` and `agent.max_tokens`, parsed once per session."""

    enabled: bool
    context_length: int
    threshold: int                     # compact when a request would carry this many tokens
    tail_budget: int                   # tokens of verbatim recent rows
    protect_first_n: int               # rows kept ahead of the summary until the first compaction
    protect_last_n: int
    max_attempts: int                  # compactions per turn
    abort_on_failure: bool             # a failed summary leaves the rows unchanged instead of a fallback
    input_window: int                  # the window minus the output reservation
    image_cost: int = DEFAULT_IMAGE_COST  # tokens one picture costs on this route

    @classmethod
    def from_config(cls, config: Config, window: int | None = None, *, stated: int | None = None) -> CompactionPolicy:
        """*window*: the route's own (`hermes.model.context_window`); `model.context_length` wins
        over it, and a window the provider *stated* in an overflow error wins over both."""
        section = config.get("compression") or {}
        section = section if isinstance(section, dict) else {}
        window = stated or parse_int(config.get("model.context_length"), 0, lo=1) or window or FALLBACK_CONTEXT_LENGTH
        reserve = parse_int(config.get("agent.max_tokens"), 0, lo=0)
        effective = window - reserve if window - reserve > 0 else window
        ratio = parse_float(section.get("threshold"), 0.5, lo=0.01, hi=1.0)
        if window < _SMALL_WINDOW:  # a smaller window would compact with half of it still free
            ratio = max(ratio, _SMALL_WINDOW_RATIO)
        threshold = _threshold(effective, ratio)
        if cap := parse_int(section.get("threshold_tokens"), 0, lo=1):
            threshold = min(threshold, min(cap, window))
        tail = _tail_budget(window, threshold)
        return cls(enabled=parse_bool(section.get("enabled", True), True), context_length=window,
                   threshold=threshold, tail_budget=tail,
                   protect_first_n=parse_int(section.get("protect_first_n"), 3, lo=0),
                   protect_last_n=parse_int(section.get("protect_last_n"), 20, lo=1),
                   max_attempts=parse_int(section.get("max_attempts"), 3, lo=1, hi=10),
                   abort_on_failure=parse_bool(section.get("abort_on_summary_failure", False), False),
                   input_window=effective)

    @property
    def soft_ceiling(self) -> int:
        """Optional tail rows may overrun the budget by half, never past a fifth of the window."""
        return max(min(int(self.tail_budget * 1.5), int(self.context_length * _TAIL_SHARE)), self.tail_budget)

    @property
    def max_summary_tokens(self) -> int:
        return min(int(self.context_length * 0.05), _SUMMARY_CEILING)

    def summary_budget(self, rows: Sequence[Mapping[str, Any]]) -> int:
        return max(_MIN_SUMMARY_TOKENS, min(int(rough_rows(rows, self.image_cost) * 0.20), self.max_summary_tokens))

    def price(self, row: Mapping[str, Any]) -> int:
        return row_price(row, self.image_cost)


# Where providers state their window in an overflow error, most specific first (vLLM's
# `max_model_len`, OpenAI's "maximum context length is N", "N tokens > M maximum", Gemini's
# "supports up to N"); an error about the output cap alone names no window.
_STATED = tuple(re.compile(p) for p in (
    r"max_model_len\s*(?:is\s*)?[:=(]?\s*(\d{4,})",
    r"maximum model length\s*(?:is\s*)?[:=(]?\s*(\d{4,})",
    r"(?:max(?:imum)?|limit)\s*(?:context\s*)?(?:length|size|window)?\s*(?:is|of|:)?\s*(\d{4,})",
    r"context\s*(?:length|size|window)\s*(?:is|of|:)?\s*(\d{4,})",
    r"(\d{4,})\s*(?:token)?\s*(?:context|limit)",
    r">\s*(\d{4,})\s*(?:max|limit|token)",
    r"(\d{4,})\s*(?:max(?:imum)?)\b",
    r"supports?\s+(?:only\s+)?up\s+to\s+(\d{4,})",
))


def stated_window(message: str) -> int | None:
    """The window a provider's overflow error states (1,024 to 10M tokens), if it states one."""
    lowered = message.lower()
    if "context" not in lowered and any(w in lowered for w in ("output limit", "output tokens", "output token")):
        return None
    for match in filter(None, (pattern.search(lowered) for pattern in _STATED)):
        if 1024 <= (limit := int(match.group(1))) <= 10_000_000:
            return limit
    return None


def _threshold(effective: int, ratio: float) -> int:
    pct = int(effective * ratio)
    floored = max(pct, _MIN_CONTEXT)
    cap = int(effective * _MIN_TRIGGER_RATIO)
    if floored > pct and floored > cap:
        floored = max(pct, cap)
    return max(1, min(cap, effective - 1)) if floored >= effective else floored


def _tail_budget(window: int, threshold: int) -> int:
    floor, term = _TAIL_FLOOR, min(_TAIL_CAP, int(window * 0.025))
    share = int(threshold * 0.5)
    floor = min(floor, share)
    if threshold > _MIN_SUMMARY_TOKENS:
        term = min(term, share)
    return max(1, min(max(floor, term), int(window * _TAIL_SHARE)))


def rough(text: object) -> int:
    """Tokens of *text*: a CJK, Hangul or kana character is one; the rest are four UTF-8 bytes each."""
    if not text:
        return 0
    text = str(text)
    if text.isascii():
        return (len(text) + 3) // 4
    sparse = _DENSE.sub("", text)
    return len(text) - len(sparse) + (len(sparse.encode("utf-8", "replace")) + 3) // 4


def images(row: Mapping[str, Any]) -> int:
    content = row.get("content")
    return sum(1 for p in content if isinstance(p, Mapping) and p.get("type") in _IMAGE_PARTS) \
        if isinstance(content, list) else 0


def _shadow(row: Mapping[str, Any]) -> dict[str, Any]:
    """What of a row is priced: each picture flat (never its encoding), no opaque replay carrier, and
    `reasoning` only when no `reasoning_content` repeats it (a request carries one of the two)."""
    duplicate = isinstance(text := row.get("reasoning_content"), str) and bool(text.strip())
    shadow = {k: v for k, v in row.items() if k not in _UNPRICED and not (duplicate and k == "reasoning")}
    content = row.get("content")
    if isinstance(content, list):
        shadow["content"] = [{"type": p.get("type"), "image": "[stripped]"} if isinstance(p, Mapping)
                             and p.get("type") in _IMAGE_PARTS else p for p in content]
    return shadow


def as_main(rows: Sequence[Mapping[str, Any]], *, held: bool = True, start: int = 0) -> list[dict[str, Any]]:
    """Rows *start* onward as `main` has them when it prices them: a tool result names its tool
    (`name`, `tool_name`, from the call before it); in memory (*held*) a reply also carries
    `reasoning` (None without any), `finish_reason`, and each call `main`'s Responses `call_id` and
    `response_item_id`. The copy `main` sends (*held* False) has none of the reply's extras. A key
    already there is kept, so rows shaped once price the same."""
    names = {str(call.get("id")): str(fn.get("name") or "") for row in rows for call in row.get("tool_calls") or ()
             if isinstance(call, Mapping) and isinstance(fn := call.get("function"), Mapping)}
    shaped: list[dict[str, Any]] = []
    for row in rows[start:]:
        out = dict(row)
        if out.get("role") == "tool":
            name = names.get(str(out.get("tool_call_id")), "")
            out.setdefault("name", name)
            out.setdefault("tool_name", name)
        elif held and out.get("role") == "assistant":
            out.setdefault("reasoning", None)
            out.setdefault("finish_reason", "tool_calls" if out.get("tool_calls") else "stop")
            if calls := out.get("tool_calls"):
                out["tool_calls"] = [_envelope(c) if isinstance(c, Mapping) else c for c in calls]
        shaped.append(out)
    return shaped


def _priced(rows: Iterable[Mapping[str, Any]], image_cost: int) -> int:
    return sum(rough(str(_shadow(row))) + images(row) * image_cost for row in rows)


def rough_rows(rows: Sequence[Mapping[str, Any]], image_cost: int = DEFAULT_IMAGE_COST, *, start: int = 0,
               held: bool = True) -> int:
    """`main`'s estimate of rows *start* onward: each priced as its Python repr as `main` holds it
    (`as_main`; *held* False: without a reply's in-memory extras, as a copy of the rows is priced), each picture
    at *image_cost*. The rows before *start* only name tool results."""
    return _priced(as_main(rows, start=start, held=held), image_cost)


def row_price(row: Mapping[str, Any], image_cost: int = DEFAULT_IMAGE_COST) -> int:
    """The tail walk's price of one row: its text (a picture at *image_cost*), its calls, and a fixed
    overhead. A call is priced as `main` holds it, with the Responses-style `call_id` and
    `response_item_id` beside its id, so the walk stops where `main`'s does."""
    content = row.get("content")
    if isinstance(content, str):
        tokens = rough(content)
    elif isinstance(content, list):
        tokens = sum((image_cost * 4 if p.get("type") in _IMAGE_PARTS else len(p.get("text", "") or ""))
                     if isinstance(p, Mapping) else len(str(p)) for p in content) // 4
    else:
        tokens = len(str(content or "")) // 4
    return tokens + 10 + sum(rough(str(_envelope(call))) for call in row.get("tool_calls") or ()
                             if isinstance(call, Mapping))


def _envelope(call: Mapping[str, Any]) -> Mapping[str, Any]:
    if "call_id" in call or not isinstance(raw := call.get("id"), str):
        return call
    value = raw.strip()
    head, item = (value.split("|", 1) if "|" in value else (None, value) if value.startswith("fc_") else (value, None))
    call_id = (head or "").strip() or value
    item = (item or "").strip()
    if not item.startswith("fc_"):
        clean = re.sub(r"[^A-Za-z0-9_-]", "", call_id)
        named = next((c for c in (call_id, clean) if c.startswith("fc_") or (c.startswith("call_") and len(c) > 5)), "")
        item = (named if named.startswith("fc_") else f"fc_{named[5:]}") if named else f"fc_{clean[:48]}" if clean \
            else item
    rest = {k: v for k, v in call.items() if k != "id"}
    return {"id": call_id, "call_id": call_id, "response_item_id": item, **rest}


def request_tokens(system: str, rows: Sequence[Mapping[str, Any]], tools: Sequence[Mapping[str, Any]],
                   image_cost: int = DEFAULT_IMAGE_COST, *, sent: bool = False) -> int:
    """A whole request without a provider reading: the prompt, the rows, and the tool schemas. As
    `main` prices it at a turn's start (the rows it holds, the prompt as text) or, *sent*, before
    each request (the copy it sends, the prompt as its first row)."""
    if sent:
        prompt = _priced(({"role": "system", "content": system}, *as_main(rows, held=False)), image_cost)
    else:
        prompt = rough(system) + rough_rows(rows, image_cost)
    chars = 0
    for tool in tools:
        function = tool.get("function")
        spec: Mapping[str, Any] = function if isinstance(function, Mapping) else tool
        chars += sum(len(v) for v in (spec.get("name") or "", spec.get("description") or "") if isinstance(v, str))
        chars += len(json.dumps(spec.get("parameters") or {}, ensure_ascii=False, separators=(",", ":")))
    return prompt + ((chars + 3) // 4 if tools else 0)
