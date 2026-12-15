"""The Bedrock Converse wire, for every Bedrock model that does not speak Messages (Nova, Llama, Mistral,
DeepSeek, gpt-oss, Qwen...): `build` and the ConverseStream `Accumulator`. Pure: AWS signs the request
in `client`, and the event-stream framing is `eventstream`'s.

Converse wants strict user/assistant alternation with a user turn first and last, non-blank text, tool
results as user `toolResult` blocks, and no tool blocks at all in a request without `toolConfig`.
Reasoning replay follows the answering model (`replay_policy`): Claude takes its signed blocks back
verbatim, other models readable text only, some none.
"""

import base64
import binascii
import json
import re
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.model import reasoning as reasoning_rules
from hermes.model.errors import Classified, ModelError, Reason
from hermes.model.types import (
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    HttpRequest,
    Purpose,
    ReasoningDelta,
    Route,
    TextDelta,
    Timeouts,
    ToolCall,
    TruncatedCall,
    Usage,
)
from hermes.model.wire.anthropic import forbids_sampling, output_limit, thinking_fields
from hermes.model.wire.chat import canonical_arguments, decoded_arguments, output_cap

PLACEHOLDER = "(empty)"  # Converse rejects blank text, a lone space included
CACHE_POINT = {"cachePoint": {"type": "default"}}
# Where each family takes a cachePoint; unknown models get none (they reject the key). Nova refuses it
# on toolConfig.tools ("extraneous key [cachePoint] is not permitted").
CACHE_PLACEMENTS = (("anthropic.claude", ("system", "tools", "messages")), ("amazon.nova", ("system", "messages")))
NO_TOOLS = ("deepseek.r1", "deepseek-r1", "stability.", "cohere.embed", "amazon.titan-embed")
NO_SAMPLING = re.compile(r"^(?:[a-z]+\.)?xai\.grok", re.IGNORECASE)
CLAUDE = re.compile(r"^(?:(?:global|us|eu|apac|ap|au|jp|ca|sa|me|af)\.)?anthropic\.claude", re.IGNORECASE)
NOVA_EFFORT = {"minimal": "low", "low": "low", "medium": "medium"}  # anything stronger is high
ISSUER = "bedrock.native_assistant"  # reasoning_details record naming the model that minted a turn
STRIP_REPLAY = ("deepseek.r1", "deepseek-r1", "moonshotai.kimi-k3")
ISSUER_REPLAY = ("openai.gpt-6",)


def build(route: Route, request: ChatRequest, *, stream: bool = True) -> HttpRequest:
    model = route.model
    cache = cache_placements(route) if route.purpose is Purpose.MAIN else ()
    tools = [_tool_spec(t) for t in request.tools] if not any(p in model.lower() for p in NO_TOOLS) else []
    messages = request.messages if tools else _tool_history_as_text(request.messages)
    system, converted = convert(messages, model)
    cap = output_cap(route, request)
    max_tokens = cap if cap is not None else (output_limit(model) if "claude" in model.lower() else None)
    inference: dict[str, Any] = {} if max_tokens is None else {"maxTokens": max_tokens}
    body: dict[str, Any] = {"messages": converted}
    if system:
        body["system"] = [*system, dict(CACHE_POINT)] if "system" in cache else system
    if request.temperature is not None and not forbids_sampling(model) and not NO_SAMPLING.match(model):
        inference["temperature"] = request.temperature
    if tools:
        body["toolConfig"] = {"tools": [*tools, dict(CACHE_POINT)] if "tools" in cache else tools}
    if "messages" in cache and len(converted) >= 2:
        converted[-2]["content"].append(dict(CACHE_POINT))
    body.update(route.quirks.body)  # guardrailConfig, when the route carries one
    if route.reasoning is not None:
        _reasoning(body, inference, model, route.reasoning, max_tokens)
    if inference:
        body["inferenceConfig"] = inference
    action = "converse-stream" if stream else "converse"
    url = f"{route.endpoint.scheme}://{route.endpoint.host}/model/{urllib.parse.quote(model, safe='')}/{action}"
    timeouts = route.timeouts if request.timeout is None else Timeouts(route.timeouts.connect, request.timeout,
                                                                         request.timeout)
    return HttpRequest("POST", url, (("Content-Type", "application/json"), *route.headers), body, timeouts)


def guardrail_config(config: Mapping[str, Any]) -> dict[str, Any] | None:
    """Converse `guardrailConfig` from config `bedrock.guardrail`, or None when it names no guardrail."""
    bedrock = config.get("bedrock")
    guard = bedrock.get("guardrail") if isinstance(bedrock, Mapping) else None
    if not isinstance(guard, Mapping) or not (guard.get("guardrail_identifier") and guard.get("guardrail_version")):
        return None
    out = {"guardrailIdentifier": guard["guardrail_identifier"], "guardrailVersion": guard["guardrail_version"]}
    for source, target in (("stream_processing_mode", "streamProcessingMode"), ("trace", "trace")):
        if guard.get(source):
            out[target] = guard[source]
    return out


def guardrail_headers(config: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """The guardrail as InvokeModel takes it (Claude over Messages has no `guardrailConfig` field)."""
    guard = guardrail_config(config)
    if guard is None:
        return ()
    headers = [("X-Amzn-Bedrock-GuardrailIdentifier", str(guard["guardrailIdentifier"])),
               ("X-Amzn-Bedrock-GuardrailVersion", str(guard["guardrailVersion"]))]
    if str(guard.get("trace", "")).lower() in ("enabled", "enabled_full", "true"):
        headers.append(("X-Amzn-Bedrock-Trace", "ENABLED"))
    return tuple(headers)


def cache_placements(route: Route) -> tuple[str, ...]:
    """Where this route's requests take a cachePoint: the model family's places, or, once Bedrock has
    refused one, the places left (`quirks.cache_markers`, "none" for no place; `wire.repair` sets it)."""
    if kept := route.quirks.cache_markers:
        return () if kept == "none" else tuple(kept.split(","))
    lowered = route.model.lower()
    return next((places for family, places in CACHE_PLACEMENTS if family in lowered), ())


def _tool_spec(tool: Mapping[str, Any]) -> dict[str, Any]:
    fn = tool.get("function") or {}
    return {"toolSpec": {"name": fn.get("name", ""), "description": fn.get("description", ""),
                         "inputSchema": {"json": fn.get("parameters") or {"type": "object", "properties": {}}}}}


def _reasoning(body: dict[str, Any], inference: dict[str, Any], model: str, reasoning: reasoning_rules.Reasoning,
               max_tokens: int | None) -> None:
    """Claude's thinking fields or Nova 2's reasoningConfig, in additionalModelRequestFields; Nova at
    high effort must leave temperature, topP and maxTokens unset."""
    if CLAUDE.match(model):
        thinking = thinking_fields(reasoning, model, max_tokens or 0)
        fields = {k: thinking[k] for k in ("thinking", "output_config") if k in thinking}
        if (fields.get("thinking") or {}).get("type") == "enabled":
            if "claude-3" not in model.lower():  # 3.7 has no interleaved thinking
                fields["anthropic_beta"] = ["interleaved-thinking-2025-05-14"]
            inference["temperature"] = thinking.get("temperature", 1)
            if max_tokens is not None:
                inference["maxTokens"] = thinking.get("max_tokens", max_tokens)
    elif "amazon.nova-2-lite" in model.lower() and reasoning.enabled:
        effort = NOVA_EFFORT.get(str(reasoning.effort or "medium").lower(), "high")
        fields = {"reasoningConfig": {"type": "enabled", "maxReasoningEffort": effort}}
        if effort == "high":
            for key in ("temperature", "topP", "maxTokens"):
                inference.pop(key, None)
    else:
        return
    if fields:
        body["additionalModelRequestFields"] = fields


# Messages ----------------------------------------------------------------------------------------


def convert(messages: Sequence[Mapping[str, Any]], model: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Chat-shape messages as Converse `(system blocks, messages)`."""
    policy = replay_policy(model)
    loop_start = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), -1)
    system: list[dict[str, Any]] = []
    out: list[dict[str, Any]] = []

    def append(role: str, blocks: list[dict[str, Any]]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for index, message in enumerate(messages):
        role, content = message.get("role"), message.get("content")
        if role == "system":
            system.extend(_system(content))
        elif role == "tool":
            text = content if isinstance(content, str) else json.dumps(content)
            append("user", [{"toolResult": {"toolUseId": message.get("tool_call_id", ""),
                                            "content": [{"text": _safe(text)}]}}])
        elif role == "assistant":
            issuer = _issuer(message)
            own = issuer is not None and issuer == model
            keep = _replay_filter(policy, issuer, own, in_loop=index >= loop_start)
            blocks = [kept for kept in map(keep, _assistant(message, policy == "signed", own)) if kept is not None]
            append("assistant", blocks or [{"text": PLACEHOLDER}])
        elif role == "user":
            append("user", _content(content))
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"text": PLACEHOLDER}]})
    if out and out[-1]["role"] != "user":
        out.append({"role": "user", "content": [{"text": PLACEHOLDER}]})
    return system, out


def _safe(text: Any) -> str:
    text = "" if text is None else str(text)
    return text if text.strip() else PLACEHOLDER


def _system(content: Any) -> list[dict[str, Any]]:
    parts = [content] if isinstance(content, str) else content if isinstance(content, list) else []
    texts = [p.get("text", "") if isinstance(p, dict) and p.get("type") == "text" else p for p in parts]
    return [{"text": t} for t in texts if isinstance(t, str) and t.strip()]


def _content(content: Any) -> list[dict[str, Any]]:
    if not isinstance(content, list):
        return [{"text": _safe(content)}]
    blocks: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            blocks.append({"text": _safe(part)})
        elif isinstance(part, dict) and part.get("type") == "text":
            blocks.append({"text": _safe(part.get("text"))})
        elif isinstance(part, dict) and part.get("type") == "image_url":
            image = part.get("image_url")
            url = str(image.get("url") or "") if isinstance(image, dict) else ""
            blocks.append(_image(url) if url.startswith("data:") else {"text": f"[Image: {url}]"})
    return blocks or [{"text": PLACEHOLDER}]


def _image(url: str) -> dict[str, Any]:
    """A data URL as a Converse image: the JSON wire carries the bytes base64-encoded."""
    header, _, data = url.partition(",")
    media = header[5:].split(";")[0] or "image/jpeg"
    try:
        raw = base64.b64decode(data)
    except (binascii.Error, ValueError):
        raw = data.encode()
    return {"image": {"format": media.split("/")[-1] if "/" in media else "jpeg",
                      "source": {"bytes": base64.b64encode(raw).decode("ascii")}}}


def _tool_history_as_text(messages: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    """Converse refuses toolUse/toolResult blocks without toolConfig: a request without tools tells its
    tool history as assistant text (never user: a tool's output must not read as the user's words)."""
    if not any(m.get("role") == "tool" or m.get("tool_calls") for m in messages):
        return messages
    out: list[Mapping[str, Any]] = []
    for message in messages:
        if message.get("role") == "tool":
            result = _plain(message.get("content"))
            out.append({"role": "assistant", "content": f"[Tool result {message.get('tool_call_id') or ''}]: {result}"})
        elif message.get("role") == "assistant" and message.get("tool_calls"):
            calls = "\n".join(f"  {(c.get('function') or {}).get('name') or 'tool'}"
                              f"({(c.get('function') or {}).get('arguments') or ''})"
                              for c in message["tool_calls"] if isinstance(c, dict))
            text = _plain(message.get("content"))
            out.append({**{k: v for k, v in message.items() if k != "tool_calls"},
                        "content": (text + "\n" if text else "") + f"[Tool calls:\n{calls}\n]"})
        else:
            out.append(message)
    return out


def _plain(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(p if isinstance(p, str) else str(p.get("text") or "") if isinstance(p, dict) and p.get(
            "type") in (None, "text") else "[non-text content]" for p in content)
    return "" if content is None else str(content)


def _assistant(message: Mapping[str, Any], claude: bool, own: bool) -> list[dict[str, Any]]:
    """Reasoning first (Converse wants it ahead of toolUse), then text, then the calls."""
    blocks = _reasoning_blocks(message, claude, own)
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        blocks.append({"text": content})
    elif isinstance(content, list):
        blocks.extend(_content(content))
    for call in message.get("tool_calls") or ():
        fn = call.get("function") or {}
        args = fn.get("arguments", "{}")
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            parsed = {}
        blocks.append({"toolUse": {"toolUseId": call.get("id", ""), "name": fn.get("name", ""), "input": parsed}})
    return blocks


def _reasoning_blocks(message: Mapping[str, Any], claude: bool, own: bool) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for detail in message.get("reasoning_details") or ():
        if not isinstance(detail, Mapping):
            continue
        kind, thought = detail.get("type"), detail.get("thinking")
        if kind == "thinking" and isinstance(thought, str) and thought.strip():
            if (claude or own) and detail.get("signature"):
                blocks.append(_reasoning_text(thought, str(detail["signature"])))
            elif not claude:
                blocks.append(_reasoning_text(thought, None))
        elif kind == "redacted_thinking" and (data := _base64(detail.get("data"))):
            blocks.append({"reasoningContent": {"redactedContent": data}})
    text = message.get("reasoning_content") or message.get("reasoning")
    if not blocks and not claude and isinstance(text, str) and text.strip():
        blocks.append(_reasoning_text(text, None))
    return blocks


def _reasoning_text(text: str, signature: str | None) -> dict[str, Any]:
    inner = {"text": text, **({"signature": signature} if signature else {})}
    return {"reasoningContent": {"reasoningText": inner}}


def _base64(value: Any) -> str | None:
    try:
        return base64.b64encode(base64.b64decode(value, validate=True)).decode() if isinstance(value, str) and \
            value else None
    except (binascii.Error, ValueError):
        return None


def _issuer(message: Mapping[str, Any]) -> str | None:
    return next((str(d["model"]) for d in message.get("reasoning_details") or ()
                 if isinstance(d, Mapping) and d.get("type") == ISSUER and isinstance(d.get("model"), str)), None)


def replay_policy(model: str) -> str:
    """`signed` (Claude: every block verbatim), `issuer` (OpenAI's reasoning GPTs: only their own turns'),
    `strip` (DeepSeek R1, Kimi K3: none from earlier turns), `unsigned` (readable text only)."""
    lowered = model.lower()
    if "claude" in lowered:
        return "signed"
    if any(p in lowered for p in ISSUER_REPLAY):
        return "issuer"
    return "strip" if any(p in lowered for p in STRIP_REPLAY) else "unsigned"


Filter = Callable[[dict[str, Any]], dict[str, Any] | None]


def _verbatim(block: dict[str, Any]) -> dict[str, Any] | None:
    return block


def _without_reasoning(block: dict[str, Any]) -> dict[str, Any] | None:
    return None if "reasoningContent" in block else block


def _unsigned(block: dict[str, Any]) -> dict[str, Any] | None:
    reasoning = block.get("reasoningContent")
    if not isinstance(reasoning, dict):
        return block
    text = (reasoning.get("reasoningText") or {}).get("text")
    return _reasoning_text(text, None) if isinstance(text, str) and text.strip() else None


FILTERS: Mapping[str, tuple[Filter, Filter]] = {  # policy -> (turns before the tool loop, inside it)
    "signed": (_verbatim, _verbatim), "strip": (_without_reasoning, _verbatim),
    "unsigned": (_unsigned, _verbatim), "issuer": (_without_reasoning, _without_reasoning),
}


def _replay_filter(policy: str, issuer: str | None, own: bool, *, in_loop: bool) -> Filter:
    """A turn another model stamped never gets the in-flight loop's verbatim replay (its sealed blobs open
    only for their issuer), and Claude gets no reasoning from another family's turn."""
    prior, loop = FILTERS[policy]
    if own:
        return _verbatim if in_loop or policy in ("unsigned", "issuer") else prior
    if issuer is not None:
        return _without_reasoning if policy == "signed" and replay_policy(issuer) != "signed" else prior
    return loop if in_loop else prior


# Stream ------------------------------------------------------------------------------------------

_STOP = {"end_turn": Finish.STOP, "stop_sequence": Finish.STOP, "tool_use": Finish.TOOL_CALLS,
         "max_tokens": Finish.LENGTH, "content_filtered": Finish.CONTENT_FILTER,
         "guardrail_intervened": Finish.CONTENT_FILTER, "model_context_window_exceeded": Finish.LENGTH}


@dataclass(slots=True)
class _Block:
    kind: str = "text"
    parts: list[str] = field(default_factory=list)
    call_id: str = ""
    name: str = ""
    signature: str = ""
    redacted: list[str] = field(default_factory=list)


def converse_events(reply: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A non-streamed `/converse` reply as the ConverseStream events the `Accumulator` folds: one
    block per content item in order, then the stop and the usage (`main` reads both shapes the same)."""
    events: list[dict[str, Any]] = []
    content = ((reply.get("output") or {}).get("message") or {}).get("content") or []
    for index, block in enumerate(item for item in content if isinstance(item, Mapping)):
        if isinstance(text := block.get("text"), str):
            events.append({"contentBlockDelta": {"contentBlockIndex": index, "delta": {"text": text}}})
        elif isinstance(tool := block.get("toolUse"), Mapping):
            start = {"toolUse": {"toolUseId": tool.get("toolUseId", ""), "name": tool.get("name", "")}}
            arguments = json.dumps(tool.get("input") if tool.get("input") is not None else {}, ensure_ascii=False)
            events.append({"contentBlockStart": {"contentBlockIndex": index, "start": start}})
            carried = {"toolUse": {"input": arguments}}
            events.append({"contentBlockDelta": {"contentBlockIndex": index, "delta": carried}})
        elif isinstance(thought := block.get("reasoningContent"), Mapping):
            readable = thought.get("reasoningText") if isinstance(thought.get("reasoningText"), Mapping) else {}
            delta = {"text": readable.get("text") or "", "signature": readable.get("signature") or ""}
            if thought.get("redactedContent"):
                delta["redactedContent"] = thought["redactedContent"]
            events.append({"contentBlockDelta": {"contentBlockIndex": index, "delta": {"reasoningContent": delta}}})
    events.append({"messageStop": {"stopReason": reply.get("stopReason") or "end_turn"}})
    if isinstance(usage := reply.get("usage"), Mapping):
        events.append({"metadata": {"usage": dict(usage)}})
    return events


@dataclass(slots=True)
class Accumulator:
    """Folds ConverseStream events (`{"<eventType>": payload}`) into one turn. Blocks are keyed by the
    `contentBlockIndex` Bedrock stamps on each event: text blocks get no contentBlockStart."""

    model: str = ""
    blocks: dict[int, _Block] = field(default_factory=dict)
    stop: str | None = None
    usage: dict[str, int] = field(default_factory=dict)

    def feed(self, event: Mapping[str, Any]) -> list[Delta]:
        if start := event.get("contentBlockStart"):
            tool = (start.get("start") or {}).get("toolUse")
            block = self.blocks.setdefault(int(start.get("contentBlockIndex", len(self.blocks))), _Block())
            if isinstance(tool, Mapping):
                block.kind, block.call_id = "tool", str(tool.get("toolUseId", ""))
                block.name = str(tool.get("name", ""))
        elif delta_event := event.get("contentBlockDelta"):
            return self._delta(self.blocks.setdefault(int(delta_event.get("contentBlockIndex", 0)), _Block()),
                               delta_event.get("delta") or {})
        elif stop := event.get("messageStop"):
            self.stop = str(stop.get("stopReason") or "end_turn")
        elif metadata := event.get("metadata"):
            raw = metadata.get("usage") or {}
            self.usage = {k: int(v) for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool)}
        return []

    def _delta(self, block: _Block, delta: Mapping[str, Any]) -> list[Delta]:
        if isinstance(text := delta.get("text"), str):
            block.parts.append(text)
            return [TextDelta(text)] if text else []
        if isinstance(tool := delta.get("toolUse"), Mapping):
            block.parts.append(str(tool.get("input") or ""))
            return []
        reasoning = delta.get("reasoningContent")
        if not isinstance(reasoning, Mapping):
            return []
        block.kind = "reasoning"
        block.signature += str(reasoning.get("signature") or "")
        if isinstance(reasoning.get("redactedContent"), str) and reasoning["redactedContent"]:
            block.redacted.append(reasoning["redactedContent"])
        if isinstance(thought := reasoning.get("text"), str) and thought:
            block.parts.append(thought)
            return [ReasoningDelta(thought)]
        return []

    def tool_names(self) -> tuple[str, ...]:
        return tuple(block.name for block in self.blocks.values() if block.kind == "tool")

    def finish_turn(self) -> AssistantTurn:
        if self.stop is None:
            raise ModelError(Classified(Reason.incomplete_response, None, "Bedrock stream ended before messageStop"))
        finish = _STOP.get(self.stop, Finish.OTHER)
        text, reasoning, details, calls, truncated = [], [], [], [], []
        for index in sorted(self.blocks):
            block = self.blocks[index]
            joined = "".join(block.parts)
            if block.kind == "text":
                text.append(joined)
            elif block.kind == "reasoning":
                if joined:
                    reasoning.append(joined)
                    details.append({"type": "thinking", "thinking": joined,
                                    **({"signature": block.signature} if block.signature else {})})
                details.extend({"type": "redacted_thinking", "data": data} for data in block.redacted)
            elif (canonical := canonical_arguments(joined)) is None and finish is Finish.LENGTH:
                truncated.append(TruncatedCall(block.call_id, block.name))
            else:
                # Stored as `main` stores it (`json.dumps(input_dict)`); requests send the canonical form.
                stored = decoded_arguments(joined) if canonical is not None else None
                calls.append(ToolCall(block.call_id, block.name, stored if stored is not None else joined))
        if calls and finish is Finish.STOP:
            finish = Finish.TOOL_CALLS
        if details and self.model:
            details.append({"type": ISSUER, "model": self.model})
        return AssistantTurn(text="\n".join(t for t in text if t), tool_calls=tuple(calls), finish=finish,
                             usage=self._usage(), reasoning="\n\n".join(reasoning) or None, truncated=tuple(truncated),
                             reasoning_details=tuple(details))

    def _usage(self) -> Usage | None:
        """Converse's inputTokens leave out the cached part, which the prompt count includes."""
        if not self.usage:
            return None
        read, write = self.usage.get("cacheReadInputTokens", 0), self.usage.get("cacheWriteInputTokens", 0)
        prompt = self.usage.get("inputTokens", 0) + read + write
        completion = self.usage.get("outputTokens", 0)
        return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion,
                     cache_read_tokens=read, cache_write_tokens=write)
