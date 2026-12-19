"""Every Bedrock Converse request the rewrite sends is one Bedrock takes, judged by `main`'s oracle in main's tree
(`tests/fakes/providers/bedrock_converse`: `validate_shape`, botocore's own `ParamValidator` against the
bedrock-runtime service model for ConverseStream, and `validate_conversation`, Converse's rules beyond the schema
with their real ValidationException texts: start with a user message, alternate roles, no blank text block, each
user turn answering exactly the previous turn's tool uses).

The oracle runs in this tree's interpreter (main's environment has no botocore; the oracle imports nothing of
either tree but botocore). Transcripts are the Responses differential's generator (seeded, 800): images in words and
results, JSON results, composite call ids, empty assistant text beside calls, tools with `$ref`, unions, integer
enums and arrays without items; over Nova model ids and Claude and Nova ARNs (a bare Claude id goes over
InvokeModel as Anthropic Messages, not Converse, and is skipped); built by `hermes.model.build_request` as a turn
sends them.
"""

import json
import os
import random
import subprocess
import sys
from pathlib import Path
from typing import Any

from tests.differential.baseline import requires_baseline
from tests.differential.test_model_responses_wire_vs_main import tools, transcript

from hermes.model import ChatRequest, Reasoning, RouteRequest, build_request, resolve

MAIN_TREE = Path(os.environ.get("HERMES_MAIN") or "/home/dev/workspaces/_refs/hermes-baseline")
ORACLE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from tests.fakes.providers.bedrock_converse import Rejection, validate_conversation, validate_shape\n"
    "out = []\n"
    "for case in json.load(sys.stdin):\n"
    "    try:\n"
    "        validate_shape('ConverseStream', case['model'], case['body'])\n"
    "        validate_conversation(case['body'], {}, set())\n"
    "        out.append(None)\n"
    "    except Rejection as refused:\n"
    "        out.append(str(refused.args))\n"
    "print(json.dumps(out))\n"
)
MODELS = ["us.anthropic.claude-sonnet-4-5-20250929-v1:0", "us.amazon.nova-pro-v1:0", "us.amazon.nova-2-lite-v1:0",
          "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.anthropic.claude-sonnet-4-5-20250929-v1:0",
          "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-pro-v1:0"]


@requires_baseline
def test_every_converse_request_is_one_bedrock_takes() -> None:
    rng = random.Random(2512)
    cases: list[dict[str, Any]] = []
    inputs = []
    for _ in range(800):
        model = rng.choice(MODELS)
        route = resolve(RouteRequest(provider="bedrock", model=model, api_key="k",
                                     base_url="https://bedrock-runtime.us-east-1.amazonaws.com",
                                     reasoning=rng.choice([None, Reasoning(False)])), {"AWS_REGION": "us-east-1"})
        messages = transcript(rng)
        for message in messages:   # Responses' encrypted reasoning means nothing here; keep the rows plain
            message.pop("reasoning_details", None)
        built = build_request(route, ChatRequest(tuple(messages), tools(rng), session_id="s"))
        if not built.url.endswith("/converse-stream"):   # a bare Claude id goes over InvokeModel as Messages
            continue
        body = dict(built.body)
        cases.append({"model": model, "body": json.loads(json.dumps(body))})
        inputs.append((model, messages))
    done = subprocess.run([sys.executable, "-I", "-c", ORACLE, str(MAIN_TREE)], input=json.dumps(cases),
                          capture_output=True, text=True, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    verdicts = json.loads(done.stdout.strip().splitlines()[-1])
    refused = [(v, m, given) for v, (m, given) in zip(verdicts, inputs, strict=True) if v]
    assert len(cases) > 500, len(cases)
    assert not refused, f"{len(refused)} of {len(cases)} refused; first: {json.dumps(refused[:1])[:4000]}"
