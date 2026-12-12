"""AC1 (tool-call ids per wire) and AC15 (streamed tool-call assembly), on the Responses wire.

AC1: a call's identity arrives as a bag of spellings (`id`, `call_id`, `call|fc` composites, bare
`fc_` item ids, ids past the 64-character cap, ids reused turn after turn), and `main` re-derived
"the same call" per pass: a result keyed on the item id was sent under another call id (an orphan
output plus an unanswered call, a 400), and the `_dup<n>` renaming collided with a real id. Generated
transcripts go through `build` for each Responses backend; the `input` must pair every
`function_call` with exactly one `function_call_output` after it, carrying that call's own result,
with call ids unique, non-empty and within the cap, roles valid, and no empty message content.

AC15: a call must run only with the arguments the model finished. The same event stream, its
deltas split at arbitrary points, folds to the same `AssistantTurn`; a call cut by the output limit
is reported in `truncated`, never returned with other arguments.
"""

import json
from typing import Any

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.model import ChatRequest, Finish, RouteRequest, build_request, resolve
from hermes.model.types import TruncatedCall
from hermes.model.wire.responses_stream import Accumulator

ROUTES = {
    "openai-api": ("gpt-5.5", ""), "openai-codex": ("gpt-5.5", ""), "xai": ("grok-4", ""),
    "xai-oauth": ("grok-4", ""), "router": ("openai/gpt-5.5", ""), "meta-ai": ("muse-spark-1.2", ""),
    "azure-foundry": ("gpt-5.5", "https://example.openai.azure.com/openai/v1"),
}
ID_PART = st.sampled_from(["a", "x", "call_1", "fc_2", "terminal:0", "c" * 70, " a ", "a.b", "a_dup1"])
RAW_ID = st.one_of(ID_PART, st.tuples(ID_PART, ID_PART).map("|".join))
CONTENT = st.one_of(st.just(""), st.just(None), st.text(max_size=8),
                    st.lists(st.fixed_dictionaries({"type": st.just("text"), "text": st.text(max_size=5)}), max_size=2))


@st.composite
def transcripts(draw: st.DrawFn) -> list[dict[str, Any]]:
    """System, then rounds of user / assistant with 0..n calls (ids unique as written), each call's
    result in the run right after it (in any order). Results say which call they answer."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": draw(st.text(max_size=6))}]
    ids = draw(st.lists(RAW_ID, unique=True, max_size=8))
    serial = 0
    while ids or draw(st.booleans()):
        messages.append({"role": "user", "content": draw(CONTENT)})
        count = draw(st.integers(0, len(ids)))
        batch, ids = ids[:count], ids[count:]
        calls = []
        for raw in batch:
            call: dict[str, Any] = {"id": raw, "type": "function",
                                    "function": {"name": f"tool{serial}", "arguments": json.dumps({"n": serial})}}
            if draw(st.booleans()):
                call["call_id"] = raw.split("|", 1)[0].strip() or "call_9"
            calls.append((call, f"result-{serial}"))
            serial += 1
        messages.append({"role": "assistant", "content": draw(CONTENT),
                         **({"tool_calls": [c for c, _ in calls]} if calls or draw(st.booleans()) else {})})
        for call, result in draw(st.permutations(calls)):
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        if not ids and draw(st.booleans()):
            break
    return messages


def input_problems(items: list[dict[str, Any]]) -> list[str]:
    problems = []
    calls: dict[str, int] = {}
    answered: dict[str, int] = {}
    for index, item in enumerate(items):
        kind = item.get("type")
        if kind == "message":
            if item.get("role") not in ("user", "assistant", "developer"):
                problems.append(f"{index}: role {item.get('role')!r}")
            if item.get("role") == "assistant" and item.get("content") in ("", []):
                problems.append(f"{index}: empty assistant content")
        elif kind == "function_call":
            call_id = item.get("call_id")
            if not isinstance(call_id, str) or not call_id.strip() or len(call_id) > 64 or call_id in calls:
                problems.append(f"{index}: bad or repeated call id {call_id!r}")
            calls[call_id] = index
        elif kind == "function_call_output":
            call_id = item.get("call_id")
            if call_id not in calls or call_id in answered:
                problems.append(f"{index}: output {call_id!r} answers no open call")
            answered[call_id] = index
        elif kind != "reasoning":
            problems.append(f"{index}: item type {kind!r}")
        if "id" in item and not str(item["id"]).strip():
            problems.append(f"{index}: empty item id")
    problems += [f"call {c!r} unanswered" for c in calls if c not in answered]
    return problems


AC1_CASES = [
    # main: a result keyed on the item id went out under `call_abc`, the call under `call_xyz`.
    [{"role": "user", "content": "go"},
     {"role": "assistant", "content": "", "tool_calls": [{"id": "fc_abc", "call_id": "call_xyz", "type": "function",
                                                          "function": {"name": "tool0", "arguments": "{}"}}]},
     {"role": "tool", "tool_call_id": "fc_abc", "content": "result-0"}],
    # main: `a` and `a|x` collapsed onto one key; the second call's result was presented as the first's.
    [{"role": "user", "content": "go"},
     {"role": "assistant", "content": "", "tool_calls": [
         {"id": "a", "type": "function", "function": {"name": "tool0", "arguments": "{}"}},
         {"id": "a|x", "type": "function", "function": {"name": "tool1", "arguments": "{}"}}]},
     {"role": "tool", "tool_call_id": "a|x", "content": "result-1"},
     {"role": "tool", "tool_call_id": "a", "content": "result-0"}],
]


@given(messages=transcripts(), provider=st.sampled_from(sorted(ROUTES)))
@example(messages=AC1_CASES[0], provider="openai-codex")
@example(messages=AC1_CASES[1], provider="openai-api")
def test_every_call_is_answered_by_its_own_result(messages: list[dict[str, Any]], provider: str) -> None:
    model, base_url = ROUTES[provider]
    route = resolve(RouteRequest(provider=provider, model=model, base_url=base_url, api_key="k"), {})
    items = build_request(route, ChatRequest(tuple(messages), (), session_id="s")).body["input"]
    assert input_problems(items) == []
    # Lossless: the n-th call written is the n-th function_call, and its output is its own result.
    outputs = {item["call_id"]: item["output"] for item in items if item["type"] == "function_call_output"}
    sent = [item for item in items if item["type"] == "function_call"]
    written = [call for m in messages if m["role"] == "assistant" for call in m.get("tool_calls", ())]
    assert [item["name"] for item in sent] == [call["function"]["name"] for call in written]
    for item in sent:
        assert outputs[item["call_id"]] == "result-" + item["name"].removeprefix("tool")


# Stream ----------------------------------------------------------------------------------------

TEXT = st.text(alphabet=st.sampled_from(list('ab }{",\\\n é')), max_size=12)
ARGS = st.dictionaries(TEXT, st.one_of(TEXT, st.integers(), st.booleans()), max_size=3)


def split(text: str, cuts: list[int]) -> list[str]:
    points = sorted({min(c, len(text)) for c in cuts})
    return [text[a:b] for a, b in zip([0, *points], [*points, len(text)], strict=True) if text[a:b]]


@st.composite
def replies(draw: st.DrawFn) -> dict[str, Any]:
    return {"summaries": draw(st.lists(TEXT.filter(bool), max_size=3)), "text": draw(TEXT),
            "calls": draw(st.lists(ARGS.map(json.dumps), max_size=3)), "done": draw(st.booleans()),
            "end": draw(st.sampled_from(["completed", "max_output_tokens", None]))}


def events(reply: dict[str, Any], cuts: list[int]) -> list[dict[str, Any]]:
    """One reply as a server streams it: reasoning, a message, calls; deltas split at *cuts*."""
    out: list[dict[str, Any]] = [{"type": "response.output_item.added", "output_index": 0,
                                  "item": {"type": "reasoning", "id": "rs_1"}}]
    for n, summary in enumerate(reply["summaries"]):
        out += [{"type": "response.reasoning_summary_text.delta", "output_index": 0, "item_id": "rs_1",
                 "summary_index": n, "delta": piece} for piece in split(summary, cuts)]
    if reply["done"]:
        out.append({"type": "response.output_item.done", "output_index": 0, "item": {
            "type": "reasoning", "id": "rs_1", "encrypted_content": "blob",
            "summary": [{"type": "summary_text", "text": s} for s in reply["summaries"]]}})
    out.append({"type": "response.output_item.added", "output_index": 1, "item": {"type": "message", "id": "msg_1"}})
    out += [{"type": "response.output_text.delta", "output_index": 1, "item_id": "msg_1", "delta": piece}
            for piece in split(reply["text"], cuts)]
    for n, arguments in enumerate(reply["calls"], start=2):
        item = {"type": "function_call", "id": f"fc_{n}", "call_id": f"call_{n}", "name": "write_file"}
        out.append({"type": "response.output_item.added", "output_index": n, "item": {**item, "arguments": ""}})
        out += [{"type": "response.function_call_arguments.delta", "output_index": n, "item_id": f"fc_{n}",
                 "delta": piece} for piece in split(arguments, cuts)]
        if reply["done"]:
            status = "incomplete" if reply["end"] == "max_output_tokens" else "completed"
            out.append({"type": "response.output_item.done", "output_index": n,
                        "item": {**item, "arguments": arguments, "status": status}})
    if reply["end"] == "completed":
        out.append({"type": "response.completed", "response": {"status": "completed", "usage": {"input_tokens": 3}}})
    elif reply["end"]:
        out.append({"type": "response.incomplete", "response": {
            "status": "incomplete", "incomplete_details": {"reason": reply["end"]}}})
    return out


def fold(stream: list[dict[str, Any]]):
    accumulator = Accumulator()
    for event in stream:
        accumulator.feed(event)
    return accumulator.finish_turn()


@given(reply=replies(), first=st.lists(st.integers(0, 40), max_size=6), second=st.lists(st.integers(0, 40), max_size=6))
def test_any_chunking_folds_to_the_same_turn(reply: dict[str, Any], first: list[int], second: list[int]) -> None:
    assert fold(events(reply, first)) == fold(events(reply, second)) == fold(events(reply, []))


@given(arguments=ARGS.map(json.dumps), cut=st.integers(0, 60), cuts=st.lists(st.integers(0, 60), max_size=4),
       done=st.booleans())
@example(arguments='{"path": "a.py", "content": "x = [1, 2, ]"}', cut=38, cuts=[], done=True)
def test_a_call_cut_by_the_output_limit_never_runs(arguments: str, cut: int, cuts: list[int], done: bool) -> None:
    prefix = arguments[:min(cut, len(arguments) - 1)]
    reply = {"summaries": [], "text": "", "calls": [prefix], "done": done, "end": "max_output_tokens"}
    turn = fold(events(reply, cuts))
    assert turn.finish is Finish.LENGTH and turn.tool_calls == ()
    assert turn.truncated == (TruncatedCall("call_2", "write_file"),)
