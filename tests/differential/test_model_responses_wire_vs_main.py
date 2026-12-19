"""Every Responses request the rewrite sends parses as the OpenAI SDK's own request type, judged by `main`'s oracle
(`tests/fakes/providers/openai_responses.validate_request` in main's tree: the SDK's `ResponseCreateParams` with
every nested `input` item and tool forced through its pydantic validator, and the vendor's documented deviation, a
replayed item without its id under `store: false`). An image without `detail` is given the API's default (`auto`)
first: the SDK type marks it required, the API does not, and `main` omits it too. On the Codex backend, which takes
only typed parts (`main` and the rewrite both send assistant text as `output_text` there), an assistant message
without `status`, its `output_text` parts without `annotations`, is the backend's own accepted shape.

tests/property/test_model_responses_wire.py proves call/result pairing by its own rules; this proves the whole
body is a request the API's types accept, for every Responses backend (OpenAI API, Codex, xAI, a router, Meta,
Azure Foundry): replayed encrypted reasoning with and without summaries, images in user words and in results,
results that are JSON, empty assistant text beside calls, tools with `$ref`, unions, integer enums and arrays
without items. Transcripts are generated (seeded, 1200) and built by `hermes.model.build_request`.
"""

import base64
import json
import random
from typing import Any

from tests.differential.baseline import requires_baseline, run_baseline
from tests.differential.test_model_gemini_wire_vs_main import SCHEMAS, TEXTS, V1_GAPS

from hermes.model import ChatRequest, Reasoning, RouteRequest, build_request, resolve

MAIN = (
    "import json, sys\n"
    "from tests.fakes.providers.openai_responses import validate_request\n"
    "def defaulted(node, codex):\n"
    "    if isinstance(node, list):\n"
    "        return [defaulted(n, codex) for n in node]\n"
    "    if isinstance(node, dict):\n"
    "        out = {k: defaulted(v, codex) for k, v in node.items()}\n"
    "        if out.get('type') == 'input_image':   # the API defaults detail to auto; the SDK type requires it\n"
    "            out.setdefault('detail', 'auto')\n"
    "        if codex and out.get('role') == 'assistant' and isinstance(out.get('content'), list):\n"
    "            out.setdefault('status', 'completed')   # Codex takes typed assistant text without a status\n"
    "            for part in out['content']:   # and without annotations\n"
    "                if isinstance(part, dict) and part.get('type') == 'output_text':\n"
    "                    part.setdefault('annotations', [])\n"
    "        return out\n"
    "    return node\n"
    "cases = json.load(sys.stdin)\n"
    "print(json.dumps([validate_request(defaulted(c['body'], c['codex'])) for c in cases]))\n"
)

ROUTES = [("openai-api", "gpt-5.5", ""), ("openai-codex", "gpt-5.5", ""), ("xai", "grok-4", ""),
          ("router", "openai/gpt-5.5", ""), ("meta-ai", "muse-spark-1.2", ""),
          ("azure-foundry", "gpt-5.5", "https://example.openai.azure.com/openai/v1")]
PIXEL = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
NAMES = ["terminal", "read_file", "mcp_server_tool", "web-search"]


def said(rng: random.Random) -> Any:
    if rng.random() < 0.2:
        return [{"type": "text", "text": rng.choice(TEXTS[1:])},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PIXEL}",
                                                 **({"detail": "high"} if rng.random() < 0.5 else {})}}]
    return rng.choice(TEXTS[1:])


def reasoning(rng: random.Random, n: int) -> list[dict[str, Any]]:
    kinds = rng.sample(["plain", "summary", "stamped"], rng.randint(0, 2))
    out = []
    for kind in kinds:
        item: dict[str, Any] = {"type": "reasoning", "id": f"rs_{n}_{kind}", "encrypted_content": f"enc-{n}-{kind}"}
        if kind == "summary":
            item["summary"] = [{"type": "summary_text", "text": "weighed it"}]
        if kind == "stamped":
            item["_issuer_model"] = "gpt-5.5"
        out.append(item)
    return out


def transcript(rng: random.Random) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": rng.choice(["sys", "", "be brief"])}]
    serial = 0
    for _turn in range(rng.randint(1, 4)):
        messages.append({"role": "user", "content": said(rng)})
        for _step in range(rng.randint(0, 2)):
            calls = []
            for _ in range(rng.randint(0, 3)):
                calls.append({"id": f"call_{serial}" if rng.random() < 0.8 else f"call_{serial}|fc_{serial}",
                              "type": "function", "function": {"name": rng.choice(NAMES), "arguments": rng.choice(
                                  ["{}", "{\"command\": \"ls\"}", "", "{bad"])}})
                serial += 1
            assistant: dict[str, Any] = {"role": "assistant", "content": rng.choice(TEXTS)}
            if calls:
                assistant["tool_calls"] = calls
            if details := reasoning(rng, serial):
                assistant["reasoning_details"] = details
            messages.append(assistant)
            for call in rng.sample(calls, len(calls)):
                result: Any = rng.choice(TEXTS)
                if rng.random() < 0.1:
                    result = [{"type": "text", "text": "shot"},
                              {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PIXEL}"}}]
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
    return messages


def tools(rng: random.Random) -> tuple[dict[str, Any], ...]:
    return tuple({"type": "function", "function": {"name": name, "description": "d",
                                                   "parameters": rng.choice(SCHEMAS + V1_GAPS)}}
                 for name in rng.sample(NAMES, rng.randint(0, 3)))


@requires_baseline
def test_every_request_parses_as_the_sdks_request_type() -> None:
    rng = random.Random(20261219)
    bodies, inputs = [], []
    for _ in range(1200):
        provider, model, base_url = rng.choice(ROUTES)
        effort = rng.choice([None, Reasoning(True, "high"), Reasoning(True, "low"), Reasoning(False)])
        route = resolve(RouteRequest(provider=provider, model=model, base_url=base_url, api_key="k",
                                     reasoning=effort), {})
        messages = transcript(rng)
        body = dict(build_request(route, ChatRequest(tuple(messages), tools(rng), session_id="s")).body)
        bodies.append({"body": json.loads(json.dumps(body)), "codex": provider == "openai-codex"})
        inputs.append((provider, messages))
    verdicts = run_baseline(MAIN, bodies)
    refused = [(v, p, m) for v, (p, m) in zip(verdicts, inputs, strict=True) if v]
    assert not refused, f"{len(refused)} of {len(bodies)} refused; first: {json.dumps(refused[:1])[:4000]}"
