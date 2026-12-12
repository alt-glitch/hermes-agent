"""Effort choices for a model picker. Reuse the provider's wire vocabulary.

Profile defaults may be clamped when crossing models. An explicit session choice
must be one the selected model can take, or the user should pick a different one.
"""

from hermes.model import reasoning as rules
from hermes.model.provider_table import catalog
from hermes.model.types import ApiMode


def _anthropic(model: str) -> tuple[str, ...]:
    from hermes.model.wire.anthropic import adaptive, thinking_fields

    levels: list[str] = []
    for level in ("none", "low", "medium", "high", "xhigh", "max"):
        fields = thinking_fields(rules.Reasoning(level != "none", level), model, 0)
        if not fields:
            continue
        if (level == "none" or (not adaptive(model) and level != "max")
                or fields.get("output_config", {}).get("effort") == level):
            levels.append(level)
    return tuple(levels)


def _gemini(model: str) -> tuple[str, ...]:
    choices: list[str] = []
    for level in rules.OPENAI_COMPAT:
        fields = rules.gemini_thinking(rules.Reasoning(level != "none", level), model)
        if fields and (fields.get("thinkingLevel") == level or fields.get("thinkingBudget") == 0):
            choices.append(level)
    return tuple(choices)


def supported_efforts(provider: str, model: str) -> tuple[str, ...]:
    """No credential lookup or provider request. Named compatible endpoints use the custom wire."""
    entry = catalog().providers.get(provider)
    if not entry:
        return rules.OPENAI_COMPAT
    target = entry.for_model(model)
    if target.wire == ApiMode.RESPONSES:
        if target.responses == "xai":
            return rules.grok_efforts(model) if rules.grok_takes_effort(model) else ()
        codex = target.responses == "codex"
        return rules.responses_vocabulary(model, codex=codex, openai_origin=not codex, official=True)
    if target.wire == ApiMode.ANTHROPIC and "claude" in model.lower():
        return _anthropic(model)
    if target.wire == ApiMode.BEDROCK:
        from hermes.model.wire.bedrock import CLAUDE

        if CLAUDE.match(model):
            return _anthropic(model)
        return rules.LOW_MEDIUM_HIGH if "amazon.nova-2-lite" in model.lower() else ()
    if target.wire == ApiMode.GEMINI or target.reasoning in ("gemini", "gemini_openai_nested"):
        return _gemini(model)
    dialect = target.reasoning
    if dialect in ("none", "lmstudio") or target.supports_reasoning == "probe":
        return ()
    if dialect == "openrouter" and not rules.supports_reasoning(target.supports_reasoning, model):
        return ()
    if dialect in ("deepseek", "deepseek_relay"):
        fields = rules.DIALECTS[dialect](rules.Reasoning(True, "low"), model, rules.Context())
        return ("none", *rules.DEEPSEEK_V4) if fields else ()
    if dialect == "kimi":
        return ("none", *rules.KIMI_K3)
    if dialect == "kimi_k2_relay":
        return ("none", *rules.KIMI_K2)
    if dialect == "actual":
        return rules.ACTUAL
    if dialect == "ox_alpha":
        return rules.OX_ALPHA
    if rules.claude_reasoning_mandatory(model):
        return _anthropic(model)
    return rules.OPENAI_COMPAT
