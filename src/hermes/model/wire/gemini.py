"""Gemini's native REST wire (AI Studio `generativelanguage.googleapis.com`, Vertex express):
`build` for `models/{model}:streamGenerateContent?alt=sse` (or `:generateContent`) and the stream
`Accumulator`. Pure: no I/O.

The transcript's chat shape becomes `contents` of strictly alternating user/model turns, the system
prompt `systemInstruction`, tools `functionDeclarations` (full JSON Schema where the API version takes
it). Gemini 3+ pairs calls and results by id. Thought signatures go back where they came from: on the
call's part, or on a text turn's last part; a call no Gemini model signed carries the documented skip
value so Gemini 3 accepts history from another provider.
"""
from __future__ import annotations

import base64
import binascii
import copy
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model import _reasoning as reasoning_rules
from hermes.model.errors import Classified, ModelError, Reason
from hermes.model.types import (
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    HttpRequest,
    ReasoningDelta,
    Route,
    TextDelta,
    Timeouts,
    ToolCall,
    Usage,
)
from hermes.model.wire.chat import canonical_arguments

SKIP_SIGNATURE = "skip_thought_signature_validator"
SIGNATURE = "gemini.thought_signature"  # reasoning_details record: {"signature", "id" for a call's}
# A model turn standing in for one that never arrived, between a tool result and the user's next words:
# merged into the result, Gemini 3 reads the words as the tool's output continuing.
INTERRUPTED = "[The previous response was interrupted before it completed.]"
CLIENT = "hermes-agent"
SUBSET_KEYS = frozenset({
    "type", "format", "title", "description", "nullable", "enum", "maxItems", "minItems", "properties", "required",
    "minProperties", "maxProperties", "minLength", "maxLength", "pattern", "example", "anyOf", "propertyOrdering",
    "default", "items", "minimum", "maximum"})
STRUCTURAL = {"array": ("items", "minItems", "maxItems"),
              "object": ("properties", "required", "minProperties", "maxProperties", "propertyOrdering")}
MAX_REF_EXPANSIONS = 256


def bare_model(model: str) -> str:
    name = model.strip()
    for prefix in ("google/", "gemini/"):
        if name.lower().startswith(prefix):
            return name[len(prefix):].strip() or name
    return name


def base_url(endpoint: Endpoint) -> str:
    """The configured base with its API version: Google's clients append it to a bare host root."""
    base = endpoint.request_url.partition("?")[0].rstrip("/")
    last = base.rsplit("/", 1)[-1].lower()
    versioned = last.startswith("v") and last[1:2].isdigit()
    if endpoint.host == "aiplatform.googleapis.com":
        if base.lower().endswith("/publishers/google"):
            return base
        if "/projects/" not in base.lower() and not versioned:
            base += "/v1beta1"
        return base + "/publishers/google"
    return base if versioned else base + "/v1beta"


def build(route: Route, request: ChatRequest, *, stream: bool = True) -> HttpRequest:
    model = bare_model(route.model)
    base = base_url(route.endpoint)
    contents, system = convert(request.messages, ids=reasoning_rules.gemini_version(model.lower()) >= (3, 0))
    declarations = [d for d in (_declaration(t, json_schema=base.lower().endswith("/v1beta"))
                                for t in request.tools) if d]
    body: dict[str, Any] = {"contents": contents}
    if system:
        body["systemInstruction"] = {"role": "system", "parts": [{"text": system}]}
    if declarations:
        body["tools"] = [{"functionDeclarations": declarations}]
    thinking = reasoning_rules.gemini_thinking(route.reasoning, model)
    generation: dict[str, Any] = {}
    if request.temperature is not None and reasoning_rules.gemini_version(model.lower()) < (3, 6):
        generation["temperature"] = request.temperature  # 3.6+ ignores sampling and slates it for removal
    cap = request.max_tokens if request.max_tokens and request.max_tokens > 0 else 0
    headroom = cap <= 0 or reasoning_rules.gemini_needs_headroom(thinking)
    generation["maxOutputTokens"] = max(cap, reasoning_rules.GEMINI_MAX_OUTPUT) if headroom else cap
    if thinking:
        generation["thinkingConfig"] = thinking
    body["generationConfig"] = generation
    method = "streamGenerateContent?alt=sse" if stream else "generateContent"
    agent = f"{CLIENT}/{route.client_version}"
    headers = (("Content-Type", "application/json"), ("Accept", "text/event-stream" if stream else "application/json"),
               ("x-goog-api-key", route.api_key.reveal()), ("User-Agent", f"{agent} (gemini-native)"),
               ("X-Goog-Api-Client", agent), *route.headers)
    timeouts = route.timeouts if request.timeout is None else Timeouts(route.timeouts.connect, request.timeout,
                                                                         request.timeout)
    return HttpRequest("POST", f"{base}/models/{model}:{method}", headers, body, timeouts)


# Messages ----------------------------------------------------------------------------------------


def convert(messages: Sequence[Mapping[str, Any]], *, ids: bool) -> tuple[list[dict[str, Any]], str]:
    """Chat-shape messages as `(contents, system text)`; *ids* sends call ids (Gemini 3+; 2.x rejects them)."""
    system: list[str] = []
    contents: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    for message in messages:
        role = str(message.get("role") or "user")
        if role == "system":
            system.append(_text(message.get("content")))
            continue
        if role in ("tool", "function"):
            contents.append({"role": "user", "parts": [_result(message, names, ids)]})
            continue
        parts = _parts(message.get("content"))
        signatures = _signatures(message)
        for call in message.get("tool_calls") or ():
            if isinstance(call, Mapping):
                parts.append(_call(call, names, signatures, ids))
        if role == "assistant" and parts and "functionCall" not in parts[-1] and (sig := signatures.get("")):
            parts[-1] = {**parts[-1], "thoughtSignature": sig}
        if parts:
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    return _alternate(contents), "\n".join(s for s in system if s).strip()


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(t for t in map(_item_text, content) if t is not None)
    return "" if content is None else str(content)


def _item_text(item: Any) -> str | None:
    if isinstance(item, Mapping) and item.get("type") == "text" and isinstance(item.get("text"), str):
        return item["text"]
    return item if isinstance(item, str) else None


def _parts(content: Any) -> list[dict[str, Any]]:
    if not isinstance(content, list):
        text = _text(content)
        return [{"text": text}] if text else []
    parts: list[dict[str, Any]] = []
    for item in content:
        text = _item_text(item)
        if text or isinstance(item, str):
            parts.append({"text": text})
        elif isinstance(item, Mapping) and (inline := _inline(item)):
            parts.append(inline)
    return parts


def _inline(item: Mapping[str, Any]) -> dict[str, Any] | None:
    image = item.get("image_url")
    url = image.get("url") if isinstance(image, Mapping) else None
    if item.get("type") != "image_url" or not isinstance(url, str) or not url.startswith("data:"):
        return None
    header, _, data = url.partition(",")
    try:
        normalized = base64.b64encode(base64.b64decode(data)).decode("ascii")
    except (binascii.Error, ValueError):
        return None
    return {"inlineData": {"mimeType": header.partition(":")[2].partition(";")[0], "data": normalized}}


def _signatures(message: Mapping[str, Any]) -> dict[str, str]:
    """Signatures by call id ("" for the text turn's): our `reasoning_details` records, and the
    `extra_content` sessions written by earlier versions carry."""
    found: dict[str, str] = {}
    for detail in message.get("reasoning_details") or ():
        if isinstance(detail, Mapping) and detail.get("type") == SIGNATURE and isinstance(detail.get("signature"), str):
            found[str(detail.get("id") or "")] = detail["signature"]
    for key, holder in [("", message), *((str(c.get("id") or ""), c) for c in message.get("tool_calls") or ()
                                         if isinstance(c, Mapping))]:
        if (legacy := _extra_signature(holder)) and key not in found:
            found[key] = legacy
    return found


def _extra_signature(holder: Mapping[str, Any]) -> str | None:
    extra = holder.get("extra_content")
    sig = (extra.get("google") or extra.get("thought_signature")) if isinstance(extra, Mapping) else None
    if isinstance(sig, Mapping):
        sig = sig.get("thought_signature") or sig.get("thoughtSignature")
    return sig if isinstance(sig, str) and sig else None


def _call(call: Mapping[str, Any], names: dict[str, str], signatures: Mapping[str, str], ids: bool) -> dict[str, Any]:
    fn = call.get("function") or {}
    call_id, name = str(call.get("id") or call.get("call_id") or ""), str(fn.get("name") or "")
    if call_id and name:
        names[call_id] = name
    raw = fn.get("arguments", "")
    try:
        args = json.loads(raw) if isinstance(raw, str) and raw else {}
    except ValueError:
        args = {"_raw": raw}
    out: dict[str, Any] = {"name": name, "args": args if isinstance(args, dict) else {"_value": args}}
    if ids and call_id:
        out["id"] = call_id
    return {"functionCall": out, "thoughtSignature": (signatures.get(call_id) if call_id else None) or SKIP_SIGNATURE}


def _result(message: Mapping[str, Any], names: Mapping[str, str], ids: bool) -> dict[str, Any]:
    """A tool result as `functionResponse`, named as its call. A result that is itself a JSON Schema goes
    as text: Gemini 3 resolves `$ref` pointers inside `response` and 400s on unknown ones."""
    call_id = str(message.get("tool_call_id") or "")
    content = _text(message.get("content"))
    try:
        parsed = json.loads(content) if content.strip().startswith(("{", "[")) else None
    except ValueError:
        parsed = None
    structured = isinstance(parsed, dict) and not _has_ref(parsed)
    response: dict[str, Any] = {"name": str(names.get(call_id) or message.get("name") or call_id or "tool"),
                                "response": parsed if structured else {"output": content}}
    if ids and call_id:
        response["id"] = call_id
    raw = message.get("content")
    if ids and isinstance(raw, list) and (images := [p for p in _parts(raw) if "inlineData" in p]):
        response["parts"] = images  # Gemini 3 takes images in a result; 2.x rejects the field
    return {"functionResponse": response}


def _has_ref(node: Any) -> bool:
    if isinstance(node, dict):
        return any((k == "$ref" and isinstance(v, str) and v.startswith("#/")) or _has_ref(v) for k, v in node.items())
    return isinstance(node, list) and any(_has_ref(item) for item in node)


def _alternate(contents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same-role neighbours merge (Gemini 400s on two in a row), except a tool result and the user's own
    words, which a placeholder model turn keeps apart."""
    merged: list[dict[str, Any]] = []
    for content in contents:
        previous = merged[-1] if merged else None
        same = previous is not None and previous["role"] == content["role"]
        if same and content["role"] == "user" and _results(previous) != _results(content):
            same = False
            merged.append({"role": "model", "parts": [{"text": INTERRUPTED}]})
        if same and previous is not None:
            previous["parts"].extend(content["parts"])
        else:
            merged.append(content)
    return merged


def _results(content: Mapping[str, Any] | None) -> bool:
    return content is not None and any(isinstance(p, dict) and "functionResponse" in p for p in content["parts"])


# Tools -------------------------------------------------------------------------------------------


def _declaration(tool: Mapping[str, Any], *, json_schema: bool) -> dict[str, Any] | None:
    fn = tool.get("function")
    if not isinstance(fn, Mapping) or not isinstance(fn.get("name"), str) or not fn["name"]:
        return None
    out: dict[str, Any] = {"name": fn["name"]}
    if isinstance(fn.get("description"), str) and fn["description"]:
        out["description"] = fn["description"]
    if isinstance(fn.get("parameters"), Mapping):
        if json_schema:
            out["parametersJsonSchema"] = json_schema_parameters(fn["parameters"])
        else:
            out["parameters"] = _subset(fn["parameters"]) or {"type": "object", "properties": {}}
    return out


def json_schema_parameters(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The schema as-is but for what Google refuses: root `$schema`, and `$ref` indirection (inlined;
    a schema whose references do not all resolve goes untouched so the provider names the problem)."""
    if not schema:
        return {"type": "object", "properties": {}}
    root = copy.deepcopy(dict(schema))
    root.pop("$schema", None)
    try:
        inlined = _inline_refs(root, root, [MAX_REF_EXPANSIONS], ())
    except ValueError:
        return root
    for key in ("$defs", "definitions"):
        inlined.pop(key, None)
    if not inlined:
        return {"type": "object", "properties": {}}
    if inlined.get("type") == "object" and "properties" not in inlined:
        inlined["properties"] = {}
    return inlined


def _inline_refs(node: Any, root: dict[str, Any], budget: list[int], stack: tuple[str, ...]) -> Any:
    if isinstance(node, list):
        return [_inline_refs(item, root, budget, stack) for item in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if not isinstance(ref, str):
        return {key: _inline_refs(value, root, budget, stack) for key, value in node.items()}
    budget[0] -= 1
    if ref in stack or budget[0] < 0 or not ref.startswith("#/"):
        raise ValueError(ref)
    target: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, dict) or part not in target:
            raise ValueError(ref)
        target = target[part]
    if not isinstance(target, dict):
        raise ValueError(ref)
    inlined = _inline_refs(target, root, budget, (*stack, ref))
    siblings = {k: v for k, v in node.items() if k != "$ref"}  # siblings of a $ref win over its target
    return {**inlined, **_inline_refs(siblings, root, budget, stack)} if siblings else inlined


def _subset(schema: Any) -> dict[str, Any]:
    """The OpenAPI `Schema` subset the legacy `parameters` field takes (API versions without
    `parametersJsonSchema`): unknown keys dropped, type arrays as nullable or `anyOf`, enums as strings,
    `required` limited to declared properties (one bad name fails the whole request)."""
    if not isinstance(schema, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key not in SUBSET_KEYS:
            continue
        if key == "properties":
            if isinstance(value, Mapping):
                out[key] = {name: _subset(sub) for name, sub in value.items() if isinstance(name, str)}
        elif key == "items":
            out[key] = _subset(value)
        elif key == "anyOf":
            if isinstance(value, list):
                out[key] = [_subset(item) for item in value if isinstance(item, Mapping)]
        else:
            out[key] = value
    types = out.get("type")
    if isinstance(types, list):
        out.pop("type")
        _type_union(types, out)
    if isinstance(out.get("enum"), list) and (isinstance(types, list) or out.get("type") in (
            "integer", "number", "boolean")):
        enum = list(dict.fromkeys(e for e in map(_enum_text, out["enum"]) if e is not None))
        out["enum"] = enum
        if not enum:
            out.pop("enum")
    if isinstance(out.get("required"), list):
        properties = out.get("properties")
        declared = properties if isinstance(properties, dict) else {}
        required = [name for name in out["required"] if isinstance(name, str) and name in declared]
        if required:
            out["required"] = required
        else:
            out.pop("required")
    return out


def _type_union(types: list[Any], out: dict[str, Any]) -> None:
    names = list(dict.fromkeys(t for t in types if isinstance(t, str) and t != "null"))
    if not names:
        out["type"] = "null" if "null" in types else "object"
    elif len(names) == 1:
        out["type"] = names[0]
    else:  # each branch keeps the structural keys of its own type
        moved = {key: out.pop(key) for keys in STRUCTURAL.values() for key in keys if key in out}
        out["anyOf"] = [_subset({"type": name, **{k: v for k, v in moved.items() if k in STRUCTURAL.get(name, ())}})
                        for name in names]
    if "null" in types:
        out["nullable"] = True


def _enum_text(item: Any) -> str | None:
    if isinstance(item, bool):
        return "true" if item else "false"
    if isinstance(item, int | float) and item == item and item not in (float("inf"), float("-inf")):
        return str(item)
    return item if isinstance(item, str) else None


# Stream ------------------------------------------------------------------------------------------

_FINISH = {"STOP": Finish.STOP, "MAX_TOKENS": Finish.LENGTH, "SAFETY": Finish.CONTENT_FILTER,
           "RECITATION": Finish.CONTENT_FILTER, "OTHER": Finish.STOP, "CONTINUATION": Finish.LENGTH}


@dataclass(slots=True)
class _Slot:
    id: str
    name: str
    arguments: str
    signature: str | None


@dataclass(slots=True)
class Accumulator:
    """Folds `GenerateContentResponse` events into one turn. Gemini sends each call's full arguments,
    possibly again in a later event: a resend or extension lands on the call's slot (by id on Gemini 3;
    by position, name and signature on 2.x, where a payload that does not extend the slot is a new call)."""

    text: list[str] = field(default_factory=list)
    thoughts: list[str] = field(default_factory=list)
    slots: dict[str, _Slot] = field(default_factory=dict)
    text_signature: str | None = None
    finish: str = ""
    usage: Mapping[str, Any] = field(default_factory=dict)

    def feed(self, event: Mapping[str, Any]) -> list[Delta]:
        feedback = event.get("promptFeedback")
        if isinstance(feedback, Mapping) and feedback.get("blockReason"):
            reason = str(feedback["blockReason"]).upper()
            detail = feedback.get("blockReasonMessage") or "the prompt was blocked; adjust it and try again"
            raise ModelError(Classified(Reason.content_policy_blocked, None,
                                        f"Gemini blocked this prompt (blockReason={reason}): {detail}"))
        candidates = event.get("candidates")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], Mapping):
            return []
        candidate = candidates[0]
        deltas: list[Delta] = []
        for index, part in enumerate((candidate.get("content") or {}).get("parts") or ()):
            if isinstance(part, Mapping):
                deltas.extend(self._part(index, part))
        if candidate.get("finishReason"):
            self.finish = str(candidate["finishReason"]).upper()
            self.usage = event.get("usageMetadata") or self.usage
        return deltas

    def _part(self, index: int, part: Mapping[str, Any]) -> list[Delta]:
        sig = part.get("thoughtSignature") if isinstance(part.get("thoughtSignature"), str) else None
        call = part.get("functionCall")
        if isinstance(call, Mapping) and call.get("name"):
            self._call(index, call, sig)
            return []
        if sig:
            self.text_signature = sig
        text = part.get("text")
        if not isinstance(text, str) or not text:
            return []
        if part.get("thought") is True:
            self.thoughts.append(text)
            return [ReasoningDelta(text)]
        self.text.append(text)
        return [TextDelta(text)]

    def _call(self, index: int, call: Mapping[str, Any], sig: str | None) -> None:
        name = str(call["name"])
        args = json.dumps(call.get("args") or {}, ensure_ascii=False, sort_keys=True)
        provider_id = call.get("id") if isinstance(call.get("id"), str) and call.get("id") else None
        key = f"id:{provider_id}" if provider_id else json.dumps([index, name, sig or ""])
        slot = self.slots.get(key)
        if slot is not None and not provider_id and not args.startswith(slot.arguments):
            key = next((k for k, s in self.slots.items() if k.startswith(f"{key}#") and args.startswith(s.arguments)),
                       f"{key}#{len(self.slots)}")
            slot = self.slots.get(key)
        if slot is None:
            slot = self.slots[key] = _Slot(provider_id or f"call_{uuid.uuid4().hex[:12]}", name, "", sig)
        slot.arguments = args
        slot.signature = sig or slot.signature

    def tool_names(self) -> tuple[str, ...]:
        return tuple(slot.name for slot in self.slots.values())

    def finish_turn(self) -> AssistantTurn:
        finish = _FINISH.get(self.finish, Finish.OTHER)
        calls = tuple(ToolCall(s.id, s.name, canonical_arguments(s.arguments) or "{}") for s in self.slots.values())
        if calls and finish is Finish.STOP:
            finish = Finish.TOOL_CALLS
        details = [{"type": SIGNATURE, "id": slot.id, "signature": slot.signature} for slot in self.slots.values()
                   if slot.signature]
        if self.text_signature:
            details.append({"type": SIGNATURE, "signature": self.text_signature})
        return AssistantTurn(text="".join(self.text), tool_calls=calls, finish=finish, usage=self._usage(),
                             reasoning="".join(self.thoughts) or None, reasoning_details=tuple(details))

    def _usage(self) -> Usage | None:
        """Thoughts bill as output: Gemini counts them apart from `candidatesTokenCount`."""
        if not self.usage:
            return None
        usage = self.usage

        def count(key: str) -> int:
            return int(usage.get(key) or 0)

        thoughts = count("thoughtsTokenCount")
        return Usage(prompt_tokens=count("promptTokenCount"),
                     completion_tokens=count("candidatesTokenCount") + thoughts, total_tokens=count("totalTokenCount"),
                     cache_read_tokens=count("cachedContentTokenCount"), reasoning_tokens=thoughts)
