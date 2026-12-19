"""Every Gemini request the rewrite sends is one Google takes, judged by `main`'s own validator of the published API.

The validator is `tests/fakes/providers/gemini_native.validate_generate_request` in main's tree: unknown proto
fields, role alternation, functionCall/functionResponse pairing by count, name and Gemini 3 id, the Gemini 3
thought-signature rule for the current turn, the OpenAPI `Schema` subset of `parameters` on v1, and
`parametersJsonSchema` on v1beta.

A user meets a refusal as a 400 INVALID_ARGUMENT in the middle of a conversation: after switching to Gemini from
another provider (calls nobody signed), after a result that is itself JSON or a JSON Schema, with an image, or with
a tool whose schema uses `$ref`, type unions, `anyOf` or integer enums. Transcripts are generated (seeded, 1500)
from those shapes over Gemini 2.5 and 3 on v1beta and v1, and built by `hermes.model.build_request` as a turn
sends them.
"""

import base64
import json
import random
from typing import Any

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.model import ChatRequest, Reasoning, RouteRequest, build_request, resolve
from hermes.model.wire.gemini import SIGNATURE, SKIP_SIGNATURE

MAIN = (
    "import json, sys\n"
    "from tests.fakes.providers.gemini_native import InvalidArgument, validate_generate_request\n"
    "out = []\n"
    "for case in json.load(sys.stdin):\n"
    "    try:\n"
    "        validate_generate_request(case['body'], case['version'], case['model'], set(case['issued']))\n"
    "        out.append(None)\n"
    "    except InvalidArgument as refused:\n"
    "        out.append(str(refused))\n"
    "print(json.dumps(out))\n"
)

HOST = "https://generativelanguage.googleapis.com"
ROUTES = [("gemini-3-flash-preview", "v1beta"), ("gemini-3-pro", "v1"), ("gemini-2.5-flash", "v1beta"),
          ("gemini-2.5-pro", "v1")]
PIXEL = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
TEXTS = ["", " ", "list files", "done.", "é ü", "{\"a\": 1}", "[1, 2]", "{\"$ref\": \"#/defs/x\"}",
         "{\"type\": \"object\", \"properties\": {\"x\": {\"$ref\": \"#/$defs/y\"}}}", "not json {"]
NAMES = ["terminal", "read_file", "mcp.server:tool", "web-search"]
SCHEMAS = [
    {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
    {"type": "object", "properties": {"n": {"type": ["integer", "null"]}, "mode": {"type": "integer",
                                                                                  "enum": [1, 2]}}},
    {"type": "object", "properties": {"x": {"$ref": "#/$defs/X"}}, "$defs": {"X": {"type": "object", "properties": {
        "y": {"type": "array", "items": {"$ref": "#/$defs/X"}}}}}},
    {"type": "object", "properties": {"v": {"anyOf": [{"type": "string"}, {"type": "number"}]},
                                      "list": {"type": "array", "items": {"type": "string"}}},
     "additionalProperties": False},
    {"type": "object", "properties": {}, "required": ["ghost"]},
    {},
]
# What the legacy `parameters` field (API v1) refuses and the rewrite still sends: an enum of non-strings without a
# `type`, an array without `items`. Fine on v1beta (`parametersJsonSchema`); on v1, pinned below until fixed.
V1_GAPS = [
    {"type": "object", "properties": {"mode": {"enum": [1, 2, "x"]}}},
    {"type": "object", "properties": {"tags": {"type": "array"}}},
]


def content(rng: random.Random, *, said: bool = False) -> Any:
    """A message's content; *said*: a person's words, never empty (clients send no empty message)."""
    if rng.random() < 0.15:
        return [{"type": "text", "text": rng.choice(TEXTS)},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PIXEL}"}}]
    return rng.choice(TEXTS[1:] if said else TEXTS)


def transcript(rng: random.Random) -> tuple[list[dict[str, Any]], set[str]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": rng.choice(["sys", "", "be brief"])}]
    issued: set[str] = set()
    ids = (f"call_{n}" for n in range(100))
    for turn in range(rng.randint(1, 4)):
        messages.append({"role": "user", "content": content(rng, said=True)})
        for _step in range(rng.randint(0, 2)):
            calls = [next(ids) for _ in range(rng.randint(0, 3))]
            assistant: dict[str, Any] = {"role": "assistant", "content": rng.choice(TEXTS)}
            if calls:
                assistant["tool_calls"] = [{"id": c, "type": "function", "function": {
                    "name": rng.choice(NAMES), "arguments": rng.choice(["{}", "{\"command\": \"ls\"}", "", "[1]",
                                                                         "{bad"])}} for c in calls]
            details = []
            signer = rng.random()
            if signer < 0.5:   # Gemini answered it: the first call (or the text) carries what Google issued
                signature = f"sig-{turn}-{len(messages)}"
                issued.add(signature)
                details.append({"type": SIGNATURE, "signature": signature, "id": calls[0] if calls else ""})
            elif signer < 0.6 and calls:   # an older session's extra_content
                signature = f"old-{turn}-{len(messages)}"
                issued.add(signature)
                assistant["tool_calls"][0]["extra_content"] = {"google": {"thought_signature": signature}}
            if details:
                assistant["reasoning_details"] = details
            messages.append(assistant)
            for call_id in calls:   # the transcript answers every call before anything else (agent.transcript)
                messages.append({"role": "tool", "tool_call_id": call_id, "content": content(rng)})
        if rng.random() < 0.2:
            messages.append({"role": "user", "content": rng.choice(TEXTS) or "go on"})
    if messages[-1]["role"] == "assistant":
        messages.append({"role": "user", "content": "next"})
    return messages, issued


def tools(rng: random.Random, version: str) -> tuple[dict[str, Any], ...]:
    schemas = SCHEMAS + V1_GAPS if version == "v1beta" else SCHEMAS
    return tuple({"type": "function", "function": {"name": name, "description": "d",
                                                   "parameters": rng.choice(schemas)}}
                 for name in rng.sample(NAMES, rng.randint(0, 3)))


def judged(count: int, seed: int, schemas: list[dict[str, Any]] | None = None) -> list[tuple[str, str, str, Any]]:
    """Build *count* generated requests, have main's validator judge them: the refused ones."""
    rng = random.Random(seed)
    cases, inputs = [], []
    for _ in range(count):
        model, version = rng.choice(ROUTES)
        messages, issued = transcript(rng)
        reasoning = rng.choice([None, Reasoning(True, "high"), Reasoning(True, "low"), Reasoning(False)])
        route = resolve(RouteRequest(provider="gemini", model=model, api_key="AIza-k", base_url=f"{HOST}/{version}",
                                     reasoning=reasoning), {})
        offered = tools(rng, version) if schemas is None else tuple(
            {"type": "function", "function": {"name": "terminal", "parameters": schema}} for schema in schemas)
        body = dict(build_request(route, ChatRequest(tuple(messages), offered, session_id="s")).body)
        cases.append({"body": body, "version": version, "model": model, "issued": sorted(issued)})
        inputs.append(messages)
    verdicts = run_baseline(MAIN, cases)
    return [(v, c["model"], c["version"], m) for v, c, m in zip(verdicts, cases, inputs, strict=True) if v]


@requires_baseline
def test_every_request_is_one_the_api_takes() -> None:
    refused = judged(1500, 20261219)
    assert not refused, f"{len(refused)} of 1500 refused; first: {json.dumps(refused[:2])[:3000]}"


@requires_baseline
@pytest.mark.xfail(strict=True, reason="model wire: v1 `parameters` keeps a typeless non-string enum and an "
                   "array without items (handed to the model layer's owner, plans/gateway-v1.md 'From proofs')")
@pytest.mark.parametrize("schema", V1_GAPS, ids=["typeless-int-enum", "array-without-items"])
def test_the_v1_parameters_subset_takes_what_v1_refuses(schema: dict[str, Any]) -> None:
    refused = [r for r in judged(40, 7, [schema]) if r[2] == "v1"]
    assert not refused, refused[0][0]


def _stream(rng: random.Random, step: int, gemini3: bool) -> tuple[list[dict[str, Any]], set[str]]:
    """One reply as Gemini streams it: thought and text split over events, calls (Google signs the first call of
    a step, or the text when there is none), a 2.x call sometimes sent again in a later event, then the finish."""
    issued: set[str] = set()
    events: list[dict[str, Any]] = []

    def event(parts: list[dict[str, Any]], **extra: Any) -> None:
        events.append({"candidates": [{"content": {"role": "model", "parts": parts}, **extra}]})

    for piece in rng.sample(["weigh ", "it"], rng.randint(0, 2)):
        event([{"text": piece, "thought": True}])
    for piece in rng.choice([[], ["Look"], ["Lo", "ok", "ing é"]]):
        event([{"text": piece}])
    calls = []
    for n in range(rng.randint(0, 3)):
        call: dict[str, Any] = {"name": rng.choice(NAMES), "args": rng.choice([{}, {"command": "ls"}, {"n": [1]}])}
        if gemini3:
            call["id"] = f"fc{step}-{n}"
        part: dict[str, Any] = {"functionCall": call}
        if n == 0:
            part["thoughtSignature"] = f"s{step}"
            issued.add(f"s{step}")
        calls.append(part)
    if calls:
        event(calls)
        if not gemini3 and rng.random() < 0.3:
            event(calls[-1:])   # a resend of the last call: the same arguments again
    elif rng.random() < 0.7:
        event([{"text": "", "thoughtSignature": f"t{step}"}])
        issued.add(f"t{step}")
    events.append({"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "STOP"}],
                   "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13}})
    return events, issued


@requires_baseline
def test_a_streamed_turn_replays_as_the_api_takes_it() -> None:
    """Gemini's stream folded by `Accumulator`, kept by the agent's `Transcript`, sent again by `build_request`:
    Gemini 3 takes the replay only if each step's first call carries the signature Google issued for it."""
    from hermes.agent import Transcript, UserMessage
    from hermes.model.wire.gemini import Accumulator
    from hermes.tools import Status, ToolOutcome

    rng = random.Random(1219)
    cases = []
    for _ in range(400):
        model, version = rng.choice(ROUTES)
        gemini3 = model.startswith("gemini-3")
        route = resolve(RouteRequest(provider="gemini", model=model, api_key="AIza-k", base_url=f"{HOST}/{version}"),
                        {})
        transcript = Transcript("sys")
        issued: set[str] = set()
        for turn in range(rng.randint(1, 3)):
            transcript.append_user(UserMessage.typed(rng.choice(TEXTS[1:])))
            for step in range(rng.randint(1, 3)):   # each request: after the user's words, then after results
                body = dict(build_request(route, ChatRequest(transcript.wire(), (), session_id="s")).body)
                cases.append({"body": body, "version": version, "model": model, "issued": sorted(issued)})
                sent = {part["thoughtSignature"] for content in body["contents"] for part in content["parts"]
                        if "thoughtSignature" in part}
                # every call Google signed goes back with its own signature; nothing is invented
                assert {sig for sig in issued if sig.startswith("s")} <= sent <= issued | {SKIP_SIGNATURE}, (sent,
                                                                                                          issued)
                events, signed = _stream(rng, turn * 10 + step, gemini3)
                issued |= signed
                folding = Accumulator()
                for event in events:
                    folding.feed(event)
                calls = transcript.append_assistant(folding.finish_turn())
                for call in calls:
                    transcript.start(call.id)
                    transcript.add_result(call.id, ToolOutcome(rng.choice(TEXTS[1:]), Status.OK))
                if not calls:
                    break   # the reply ended the turn
    verdicts = run_baseline(MAIN, cases)
    refused = [(v, c["model"], c["body"]["contents"]) for v, c in zip(verdicts, cases, strict=True) if v]
    assert not refused, f"{len(refused)} of {len(cases)} refused; first: {json.dumps(refused[:1])[:3000]}"
