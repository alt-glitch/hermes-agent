"""The OpenAI Responses stream: `Accumulator` folds server-sent events into one `AssistantTurn`.

The request side (`responses.build`) decides tool aliases and the reasoning issuer stamp; this side
maps replies back through the same aliases and stamps the encrypted items it keeps for replay.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.model.errors import ModelError, classify
from hermes.model.types import (
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    ReasoningDelta,
    Route,
    TextDelta,
    ToolCall,
    TruncatedCall,
    Usage,
)
from hermes.model.wire.chat import canonical_arguments
from hermes.model.wire.responses import DEFAULT_ALIASES, Backend, derive_call_id, wire_model, wire_tools

UNFINISHED = frozenset({"queued", "in_progress", "incomplete"})


@dataclass(slots=True)
class _Item:
    """One output item as it streams; `done` holds the server's final copy once it arrives."""

    kind: str = ""
    id: str = ""
    call_id: str = ""
    name: str = ""
    phase: str = ""
    text: list[str] = field(default_factory=list)
    arguments: list[str] = field(default_factory=list)
    summary: dict[int, list[str]] = field(default_factory=dict)
    done: Mapping[str, Any] | None = None

    def absorb(self, item: Mapping[str, Any]) -> None:
        self.kind = str(item.get("type") or self.kind)
        for name in ("id", "call_id", "name"):
            if isinstance(value := item.get(name), str) and value:
                setattr(self, name, value)
        if isinstance(phase := item.get("phase"), str) and phase:
            self.phase = phase.strip().lower()


@dataclass(slots=True)
class Accumulator:
    """Folds Responses server-sent events into one `AssistantTurn`. `aliases` maps wire tool names back
    (`wire_tools`); `issuer` and `model` stamp the reasoning items kept for replay."""

    aliases: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_ALIASES))
    issuer: str = ""
    model: str = ""
    items: dict[int, _Item] = field(default_factory=dict)
    by_id: dict[str, int] = field(default_factory=dict)
    status: str = ""      # the last `response.*` event that named one; "" before any did
    reason: str = ""
    usage: Usage | None = None
    summary_at: tuple[int, int] | None = None

    @classmethod
    def for_route(cls, route: Route, request: ChatRequest) -> Accumulator:
        return cls(aliases=wire_tools(route, request.tools, request.hosted)[1], issuer=Backend.of(route).issuer,
                   model=wire_model(route.model))

    def feed(self, event: Mapping[str, Any]) -> list[Delta]:
        """Fold one event in; returns the text and reasoning it carried, for a live display."""
        kind = str(event.get("type") or "")
        if kind in ("response.output_item.added", "response.output_item.done"):
            item = event.get("item")
            if isinstance(item, Mapping):
                slot = self._slot(event, item.get("id"))
                slot.absorb(item)
                if kind.endswith(".done"):
                    slot.done = item
            return []
        if kind in ("response.output_text.delta", "response.refusal.delta"):
            return self._text(event)
        if kind in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
            return self._reasoning(event, kind)
        if kind.startswith("response.function_call_arguments."):
            slot = self._slot(event, event.get("item_id"), "function_call")
            if kind.endswith(".delta"):
                slot.arguments.append(str(event.get("delta") or ""))
            elif isinstance(event.get("arguments"), str):
                slot.arguments = [event["arguments"]]  # the final string outranks the deltas, even ""
            return []
        if kind in ("response.completed", "response.incomplete", "response.failed"):
            self._terminal(event, kind)
        elif kind == "error":
            raise _stream_error(event, event.get("error"))
        return []

    def _slot(self, event: Mapping[str, Any], item_id: Any, kind: str = "") -> _Item:
        """The item an event names: by output index (some backends rotate item ids mid-stream), else id,
        else (a bare delta) the latest item of its kind."""
        index = event.get("output_index")
        if type(index) is not int:
            index = self.by_id.get(item_id) if isinstance(item_id, str) else None
            if index is None:
                last = max(self.items, default=-1)
                bare = kind and not item_id and last >= 0 and self.items[last].kind in (kind, "")
                index = last if bare else last + 1
        if isinstance(item_id, str) and item_id:
            self.by_id.setdefault(item_id, index)
        slot = self.items.setdefault(index, _Item())
        slot.kind = slot.kind or kind
        return slot

    def _text(self, event: Mapping[str, Any]) -> list[Delta]:
        slot = self._slot(event, event.get("item_id"), "message")
        delta = str(event.get("delta") or "")
        if not delta:
            return []
        slot.text.append(delta)
        # Commentary and analysis are mid-turn narration, never the answer.
        return [ReasoningDelta(delta) if slot.phase in ("commentary", "analysis") else TextDelta(delta)]

    def _reasoning(self, event: Mapping[str, Any], kind: str) -> list[Delta]:
        slot = self._slot(event, event.get("item_id"), "reasoning")
        delta = str(event.get("delta") or "")
        if not delta:
            return []
        part = event.get("summary_index") if kind.endswith("summary_text.delta") else -1
        part = part if type(part) is int else 0
        slot.summary.setdefault(part, []).append(delta)
        at = (id(slot), part)
        shown = f"\n\n{delta}" if self.summary_at is not None and self.summary_at != at else delta
        self.summary_at = at
        return [ReasoningDelta(shown)]

    def _terminal(self, event: Mapping[str, Any], kind: str) -> None:
        response: Mapping[str, Any] = event["response"] if isinstance(event.get("response"), Mapping) else {}
        status = response.get("status")
        self.status = status if isinstance(status, str) and status else kind.removeprefix("response.")
        details = response.get("incomplete_details")
        if isinstance(details, Mapping):
            self.reason = str(details.get("reason") or "").strip().lower()
        if isinstance(response.get("usage"), Mapping):
            self.usage = _usage(response["usage"])
        if kind == "response.failed" or self.status in ("failed", "cancelled"):
            raise _stream_error(response, response.get("error"))

    def tool_names(self) -> tuple[str, ...]:
        return tuple(self.aliases.get(item.name, item.name) for item in self.items.values()
                     if item.kind in ("function_call", "custom_tool_call"))

    def finish_turn(self) -> AssistantTurn:
        ordered = [self.items[i] for i in sorted(self.items)]
        finish = self._finish()
        calls, truncated = self._calls(ordered, finish)
        texts = [t for item in ordered if item.kind == "message" and item.phase not in ("commentary", "analysis")
                 if (t := _message_text(item))]
        text = "\n".join(texts).strip()
        reasoning = [r for item in ordered if (r := _reasoning_text(item))]
        if self.issuer == "xai_responses" and not text and not calls and reasoning:
            text, reasoning = _salvage(reasoning)
        if calls and finish is not Finish.LENGTH:
            finish = Finish.TOOL_CALLS
        elif finish is Finish.STOP and reasoning and not text and self.issuer in ("codex_backend", "xai_responses"):
            finish = Finish.OTHER  # these backends report a reasoning-only reply "completed" while still thinking
        return AssistantTurn(text=text, tool_calls=tuple(calls), finish=finish, usage=self.usage,
                             reasoning="\n\n".join(reasoning).strip() or None, truncated=tuple(truncated),
                             reasoning_details=tuple(self._replay_items(ordered)))

    def _finish(self) -> Finish:
        if self.status == "completed":
            return Finish.STOP
        if self.status == "incomplete":
            return {"content_filter": Finish.CONTENT_FILTER, "max_output_tokens": Finish.LENGTH}.get(
                self.reason, Finish.OTHER)
        return Finish.OTHER

    def _calls(self, ordered: list[_Item], finish: Finish) -> tuple[list[ToolCall], list[TruncatedCall]]:
        complete: list[ToolCall] = []
        truncated: list[TruncatedCall] = []
        for item in ordered:
            if item.kind not in ("function_call", "custom_tool_call"):
                continue
            text = _call_arguments(item)
            name = self.aliases.get(item.name, item.name)
            call_id = derive_call_id({"call_id": item.call_id, "id": item.id}, item.name, text, len(complete),
                               from_item=False)
            settled = self.status == "completed" and item.done is None  # announced, never confirmed
            closed = item.done is not None and str(item.done.get("status") or "completed") not in UNFINISHED
            canonical = canonical_arguments(text)
            # Never ran to its end: cut by the length limit, or the stream stopped before the call closed.
            if not (closed or settled) or (finish is Finish.LENGTH and (canonical is None or not text.strip())):
                truncated.append(TruncatedCall(call_id, name))
                continue
            # The provider's text is kept, as `main` stores it; requests send the canonical form.
            complete.append(ToolCall(call_id, name, text if text.strip() else canonical or text))
        return complete, truncated

    def _replay_items(self, ordered: list[_Item]) -> list[dict[str, Any]]:
        """The encrypted items the next request replays, stamped with who minted them."""
        out = []
        for index, item in zip(sorted(self.items), ordered, strict=True):
            done = item.done
            if done is None or item.kind not in ("reasoning", "compaction") or not done.get("encrypted_content"):
                continue
            if item.kind == "reasoning" and item.id.startswith("rs_tmp_"):
                continue  # a transient item the server never keeps
            kept: dict[str, Any] = {"type": item.kind, "encrypted_content": done["encrypted_content"]}
            if item.kind == "reasoning":
                if item.id:
                    kept["id"] = item.id
                kept["summary"] = [{"type": "summary_text", "text": part["text"]} for part in done.get("summary") or ()
                                   if isinstance(part, Mapping) and isinstance(part.get("text"), str)]
            kept.update({k: v for k, v in (("_issuer_kind", self.issuer), ("_issuer_model", self.model)) if v})
            kept["_codex_output_index"] = index
            out.append(kept)
        return out


def _call_arguments(item: _Item) -> str:
    if item.done is not None:
        final = item.done.get("arguments" if item.kind == "function_call" else "input")
        if isinstance(final, str):
            return final
        if isinstance(final, Mapping):
            return json.dumps(final, ensure_ascii=False)
    return "".join(item.arguments)


def _message_text(item: _Item) -> str:
    """The server's final copy when it sent one, else the streamed text (a refusal is the answer too)."""
    if item.done is not None and isinstance(item.done.get("content"), list):
        return "".join(str(part.get("refusal") if part.get("type") == "refusal" else part.get("text") or "")
                       for part in item.done["content"] if isinstance(part, Mapping)
                       and part.get("type") in ("output_text", "text", "refusal"))
    return "".join(item.text)


def _reasoning_text(item: _Item) -> str:
    if item.kind == "message" and item.phase in ("commentary", "analysis"):
        return _message_text(item).strip()
    if item.kind != "reasoning":
        return ""
    if item.done is not None and isinstance(item.done.get("summary"), list):
        parts = [str(p.get("text")) for p in item.done["summary"] if isinstance(p, Mapping) and p.get("text")]
        if parts:
            return "\n".join(parts).strip()
    if item.summary:
        return "\n".join("".join(item.summary[k]) for k in sorted(item.summary) if k >= 0).strip() or \
            "".join(item.summary.get(-1, ())).strip()
    text = item.done.get("text") if item.done is not None else None
    return text.strip() if isinstance(text, str) else ""


def _salvage(reasoning: list[str]) -> tuple[str, list[str]]:
    """Grok sometimes puts its final answer inside the reasoning, after a `<response>` marker."""
    joined = "\n\n".join(reasoning)
    marker = joined.rfind("<response>")
    if marker < 0:
        return "", reasoning
    answer = joined[marker + len("<response>"):].split("</response>", 1)[0].strip()
    if not answer:
        return "", reasoning
    head = joined[:marker].strip()
    return answer, [head] if head else []


def _stream_error(event: Mapping[str, Any], nested: Any) -> ModelError:
    """An `error` frame or a failed response, classified like the HTTP error it stands for."""
    def get(name: str) -> str:
        value = event.get(name)
        if value is None and isinstance(nested, Mapping):
            value = nested.get(name)
        return str(value).strip() if value is not None else ""

    code, message = get("code"), get("message") or "the stream reported an error"
    lowered = code.lower()
    status = 429 if "rate_limit" in lowered else 400 if ("invalid" in lowered or "context" in lowered) else 500
    return ModelError(classify(status, f"{code}: {message}" if code else message))


def _usage(raw: Mapping[str, Any]) -> Usage:
    details = raw.get("input_tokens_details") or {}
    output = raw.get("output_tokens_details") or {}
    return Usage(prompt_tokens=int(raw.get("input_tokens") or 0), completion_tokens=int(raw.get("output_tokens") or 0),
                 total_tokens=int(raw.get("total_tokens") or 0),
                 cache_read_tokens=int(details.get("cached_tokens") or 0),
                 cache_write_tokens=int(details.get("cache_write_tokens") or details.get("cache_creation_tokens") or 0),
                 reasoning_tokens=int(output.get("reasoning_tokens") or 0))
