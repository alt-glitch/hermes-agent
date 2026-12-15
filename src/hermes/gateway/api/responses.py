"""The output items of one `/v1/responses` turn, as `main`'s API server writes them.

`main` (`gateway/platforms/api_server_openai_routes.py`): a `reasoning` item per thinking burst (closed before
the next item opens), a `function_call` per tool call, a `function_call_output` per result, then the final
`message`. Streamed, each item is announced (`response.output_item.added`) and closed
(`response.output_item.done`) as the turn reaches it; the message item opens with the first text. The answer's
`output` (and the stream's terminal response) lists the items in that order. Item ids are derived from the
response id, the kind, the call id and the occurrence (`api_server_response_identity.next_item_id`).
"""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from hermes.core.json import JsonObject, JsonValue

_PREFIXES = {"function_call": "fc", "function_call_output": "fco", "reasoning": "rs", "message": "msg"}
_TRIMMED_ARGUMENTS = ("content", "query", "pattern", "old_string", "new_string")

type Frame = tuple[str, JsonObject]


def message_item(text: str) -> JsonObject:
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


@dataclass(slots=True)
class _Call:
    item: str
    name: str
    arguments: str
    index: int


@dataclass(slots=True)
class Items:
    """Fed the turn's reasoning, calls, results and text in order; answers the stream's frames and the
    finished output (`answer` for a plain request, `terminal` for the stream's last event)."""

    response: str
    counts: dict[tuple[str, str | None], int] = field(default_factory=dict)
    answer: list[JsonObject] = field(default_factory=list)      # the plain request's `output`, message last
    emitted: list[JsonObject] = field(default_factory=list)     # what the stream's terminal response lists
    next_index: int = 0
    reasoning: tuple[str, int, list[str]] | None = None          # the open burst: its id, index, text so far
    calls: dict[str, _Call] = field(default_factory=dict)
    message: tuple[str, int] | None = None                       # the streamed message item, once opened
    texts: list[str] = field(default_factory=list)

    def _id(self, kind: str, call: str | None = None) -> str:
        key = (kind, call)
        occurrence = self.counts.get(key, 0)
        self.counts[key] = occurrence + 1
        material = json.dumps([self.response, kind, call, False, occurrence], separators=(",", ":"))
        return f"{_PREFIXES[kind]}_{hashlib.sha256(material.encode()).hexdigest()[:24]}"

    def _index(self) -> int:
        self.next_index += 1
        return self.next_index - 1

    def think(self, text: str) -> list[Frame]:
        frames: list[Frame] = []
        if self.reasoning is None:
            self.reasoning = (self._id("reasoning"), self._index(), [])
            item, index, _parts = self.reasoning
            frames += [("response.output_item.added", {"output_index": index, "item": {
                           "id": item, "type": "reasoning", "status": "in_progress", "summary": []}}),
                       ("response.reasoning_summary_part.added", {
                           "item_id": item, "output_index": index, "summary_index": 0,
                           "part": {"type": "summary_text", "text": ""}})]
        item, index, parts = self.reasoning
        parts.append(text)
        frames.append(("response.reasoning_summary_text.delta", {"item_id": item, "output_index": index,
                                                                 "summary_index": 0, "delta": text}))
        return frames

    def _close_reasoning(self) -> list[Frame]:
        if self.reasoning is None:
            return []
        (item, index, parts), self.reasoning = self.reasoning, None
        text = "".join(parts)
        done: JsonObject = {"id": item, "type": "reasoning", "status": "completed",
                            "summary": [{"type": "summary_text", "text": text}]}
        self.answer.append(done)
        self.emitted.append(done)
        base: JsonObject = {"item_id": item, "output_index": index, "summary_index": 0}
        return [("response.reasoning_summary_text.done", {**base, "text": text}),
                ("response.reasoning_summary_part.done", {**base, "part": {"type": "summary_text", "text": text}}),
                ("response.output_item.done", {"output_index": index, "item": done})]

    def call(self, call: str, name: str, arguments: str) -> list[Frame]:
        frames = self._close_reasoning()
        shown = _redumped(arguments)
        started = _Call(self._id("function_call", call), name, shown, self._index())
        self.calls[call] = started
        self.answer.append({"id": started.item, "type": "function_call", "status": "completed", "name": name,
                            "arguments": arguments, "call_id": call})
        self.emitted.append({"type": "function_call", "name": name, "arguments": shown, "call_id": call})
        frames.append(("response.output_item.added", {"output_index": started.index, "item": {
            "id": started.item, "type": "function_call", "status": "in_progress", "name": name, "call_id": call,
            "arguments": shown}}))
        return frames

    def result(self, call: str, output: str) -> list[Frame]:
        started = self.calls.pop(call, None)
        if started is None:   # a result for a call never announced: `main` skips the orphan
            return []
        frames: list[Frame] = [("response.output_item.done", {"output_index": started.index, "item": {
            "id": started.item, "type": "function_call", "status": "completed", "name": started.name,
            "call_id": call, "arguments": started.arguments}})]
        item = self._id("function_call_output", call)
        parts: list[JsonValue] = [{"type": "input_text", "text": output}]
        self.answer.append({"id": item, "type": "function_call_output", "status": "completed", "call_id": call,
                            "output": output})
        self.emitted.append({"type": "function_call_output", "call_id": call, "output": parts})
        shown: JsonObject = {"id": item, "type": "function_call_output", "call_id": call, "output": parts,
                             "status": "completed"}
        index = self._index()
        frames += [(name, {"output_index": index, "item": shown})
                   for name in ("response.output_item.added", "response.output_item.done")]
        return frames

    def text(self, text: str) -> list[Frame]:
        frames = self._close_reasoning()
        if self.message is None:
            self.message = (self._id("message"), self._index())
            frames.append(("response.output_item.added", {"output_index": self.message[1], "item": {
                "id": self.message[0], "type": "message", "status": "in_progress", "role": "assistant",
                "content": []}}))
        self.texts.append(text)
        frames.append(("response.output_text.delta", {"item_id": self.message[0], "output_index": self.message[1],
                                                      "content_index": 0, "delta": text, "logprobs": []}))
        return frames

    def finish(self, text: str) -> list[Frame]:
        """Close what is open; *text* is the answer the message item ends with."""
        frames = self._close_reasoning()
        self.answer.append(message_item(text))
        if self.message is None:
            return frames
        item, index = self.message
        return [*frames,
                ("response.output_text.done", {"item_id": item, "output_index": index, "content_index": 0,
                                               "text": text, "logprobs": []}),
                ("response.output_item.done", {"output_index": index, "item": {
                    "id": item, "type": "message", "status": "completed", "role": "assistant",
                    "content": [{"type": "output_text", "text": text}]}})]

    def terminal(self, text: str) -> list[JsonObject]:
        """The stream's terminal `output`: the items as streamed, large tool payloads cut (the client has them
        from the incremental events), then the message."""
        return [*(_trimmed(item) for item in self.emitted), message_item(text)]


def _redumped(arguments: str) -> str:
    """The stream shows a call's arguments as `main` re-serialises the parsed object."""
    try:
        parsed: Any = json.loads(arguments)
    except ValueError:
        return arguments
    return json.dumps(parsed) if isinstance(parsed, dict) else arguments


def _trimmed(item: JsonObject) -> JsonObject:
    """`main`'s `_trim_tool_items`: long argument strings and tool outputs cut so the terminal event stays small."""
    if item.get("type") == "function_call":
        try:
            args = json.loads(str(item.get("arguments")))
        except ValueError:
            return item
        if not isinstance(args, dict):
            return item
        for key in _TRIMMED_ARGUMENTS:
            value = args.get(key)
            if isinstance(value, str) and len(value) > 500:
                args[key] = f"[{len(value)} chars — truncated for response.completed]"
        return {**item, "arguments": json.dumps(args)}
    if item.get("type") == "function_call_output":
        output = item.get("output")
        first = output[0] if isinstance(output, list) and output else None
        if isinstance(first, dict) and first.get("type") == "input_text":
            text = str(first.get("text", ""))
            if len(text) > 1000:
                cut = f"{text[:500]}...[{len(text) - 500} more chars]"
                return {**item, "output": [{"type": "input_text", "text": cut}]}
    return item
