"""Every chat-completions request the rewrite sends is one the `openai` SDK's request type takes, judged by `main`'s
oracle in main's tree (`tests/fakes/providers/chat_variants.validate_request`: the streaming
`CompletionCreateParams` forced through its pydantic validator, the dialects' documented extras such as
`reasoning_details`, `reasoning` and `provider` allowed). Routes: OpenRouter, Nous, DeepSeek, a custom local server.

The transcripts are the Responses test's generator (seeded, 1000): replayed reasoning, images in user words and
results, JSON results, composite call ids, empty assistant text beside calls, tools with `$ref`, unions, integer
enums and arrays without items; built by `hermes.model.build_request` as a turn sends them. (Anthropic Messages has
an oracle of the same kind in main's tree, `anthropic_messages.validate_request`, but needs the `anthropic` SDK,
which neither environment installs.)
"""

import json
import random

from tests.differential.baseline import requires_baseline, run_baseline
from tests.differential.test_model_responses_wire_vs_main import tools, transcript

from hermes.model import ChatRequest, Reasoning, RouteRequest, build_request, resolve

MAIN = (
    "import json, sys\n"
    "from tests.fakes.providers.chat_variants import validate_request\n"
    "print(json.dumps([validate_request(body) for body in json.load(sys.stdin)]))\n"
)

ROUTES = [("openrouter", "anthropic/claude-sonnet-4.6", ""), ("nous", "deepseek/deepseek-v4.1-flash", ""),
          ("deepseek", "deepseek-chat", ""), ("custom", "qwen3:8b", "http://127.0.0.1:11434/v1")]
EFFORTS = [None, Reasoning(True, "high"), Reasoning(True, "low"), Reasoning(False)]


@requires_baseline
def test_every_chat_request_is_one_the_sdk_type_takes() -> None:
    rng = random.Random(2026)
    bodies, inputs = [], []
    for _ in range(1000):
        provider, model, base_url = rng.choice(ROUTES)
        route = resolve(RouteRequest(provider=provider, model=model, base_url=base_url, api_key="k",
                                     reasoning=rng.choice(EFFORTS)), {})
        messages = transcript(rng)
        body = dict(build_request(route, ChatRequest(tuple(messages), tools(rng), session_id="s")).body)
        assert body.get("stream") is True, provider   # the oracle judges streaming requests, as a turn sends
        bodies.append(json.loads(json.dumps(body)))
        inputs.append((provider, messages))
    verdicts = run_baseline(MAIN, bodies)
    refused = [(v, p, m) for v, (p, m) in zip(verdicts, inputs, strict=True) if v]
    assert not refused, f"{len(refused)} of {len(bodies)} refused; first: {json.dumps(refused[:1])[:4000]}"
