"""The effort levels the model picker offers for a route (`hermes.model.supported_efforts`) are levels the route can
take: each one sends a request different from every other one offered, so no choice in the list is a no-op the
user cannot tell apart, and `none`, when offered, is a request with thinking off.

The routes are the ones people pick: OpenAI and Codex, Anthropic, Gemini 3 and 2.5, xAI, DeepSeek, Kimi, OpenRouter
and Nous relays of those families, Bedrock Claude and Nova, Meta, and OpenCode Zen's one effort-taking model. Each
offered level is resolved and built exactly as a turn does (`resolve`, `build_request`); the bodies are compared
whole. A level outside the list must be refused by the session (rpc records), so the list is the contract.
"""

import itertools
import json

import pytest

from hermes.model import ChatRequest, Reasoning, RouteRequest, build_request, resolve, supported_efforts

ROUTES = [
    ("openai-codex", "gpt-5.5"), ("openai-codex", "gpt-5.2"), ("openai-api", "gpt-5.5"),
    ("anthropic", "claude-opus-5-5"), ("anthropic", "claude-sonnet-4-6"), ("anthropic", "claude-haiku-4-5"),
    ("gemini", "gemini-3-pro"), ("gemini", "gemini-2.5-flash"), ("gemini", "gemini-2.5-pro"),
    ("xai", "grok-4"), ("xai", "grok-3-mini"), ("deepseek", "deepseek-v4-pro"), ("deepseek", "deepseek-chat"),
    ("kimi-coding", "kimi-k3"), ("openrouter", "anthropic/claude-sonnet-4.6"), ("openrouter", "openai/gpt-5.5"),
    ("openrouter", "google/gemini-2.5-pro"), ("openrouter", "deepseek/deepseek-v4.1-flash"),
    ("nous", "deepseek/deepseek-v4.1-flash"), ("nous", "moonshotai/kimi-k3"),
    ("bedrock", "us.anthropic.claude-sonnet-4-5-20250929-v1:0"), ("bedrock", "us.amazon.nova-2-lite-v1:0"),
    ("opencode-zen", "x-preview-f-free"), ("meta-ai", "muse-spark-1.2"),
]
ASK = ChatRequest(({"role": "system", "content": "s"}, {"role": "user", "content": "hi"}), (), session_id="s")


def sent(provider: str, model: str, level: str) -> str:
    reasoning = Reasoning(False) if level == "none" else Reasoning(True, level)
    route = resolve(RouteRequest(provider=provider, model=model, api_key="k", reasoning=reasoning),
                    {"AWS_REGION": "us-east-1"})
    return json.dumps(build_request(route, ASK).body, sort_keys=True)


@pytest.mark.parametrize(("provider", "model"), ROUTES, ids=[f"{p}:{m}" for p, m in ROUTES])
def test_every_offered_effort_sends_its_own_request(provider: str, model: str) -> None:
    offered = supported_efforts(provider, model)
    assert len(set(offered)) == len(offered), offered
    bodies = {level: sent(provider, model, level) for level in offered}
    alike = [(a, b) for a, b in itertools.combinations(offered, 2) if bodies[a] == bodies[b]]
    assert not alike, f"{provider} {model}: offered {offered}, these send the same request: {alike}"


@pytest.mark.parametrize(("provider", "model"), ROUTES, ids=[f"{p}:{m}" for p, m in ROUTES])
def test_offered_levels_are_known_levels(provider: str, model: str) -> None:
    """Every offered level is a level a session stores and a client can show."""
    offered = supported_efforts(provider, model)
    assert set(offered) <= {"none", "minimal", "low", "medium", "high", "xhigh", "max"}, offered
