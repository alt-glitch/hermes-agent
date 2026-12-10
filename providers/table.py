"""Provider identity: every name a user can type maps to one canonical provider id.

The main runtime, ``/model``, auth, auxiliary and vision routing, image routing and fallback
chains all canonicalize through :func:`canonical_id`, so one spelling cannot name two providers
on two surfaces. The answer is the one the main runtime has always sent requests to: the
built-in alias rows below first, then the aliases each ``ProviderProfile`` plugin declares.
Unknown names (named custom providers, ``auto``) come back lowercased and stripped.

A provider's models.dev catalog key is a different concept (``kimi-coding`` is listed as
``kimi-for-coding`` there); catalog code maps a canonical id to its catalog key, it does not
alias through it.
"""

from __future__ import annotations

# Names whose meaning is fixed by Hermes rather than by any one plugin: legacy spellings, local
# servers that share the generic OpenAI-compatible ``custom`` provider, and short names that two
# plugins could both claim. They win over plugin-declared aliases.
BUILTIN_ALIASES: dict[str, str] = {
    "glm": "zai", "z-ai": "zai", "z.ai": "zai", "zhipu": "zai",
    "google": "gemini", "google-gemini": "gemini", "google-ai-studio": "gemini",
    "x-ai": "xai", "x.ai": "xai", "grok": "xai",
    "xai-oauth": "xai-oauth", "x-ai-oauth": "xai-oauth", "grok-oauth": "xai-oauth", "xai-grok-oauth": "xai-oauth",
    "kimi": "kimi-coding", "kimi-for-coding": "kimi-coding", "moonshot": "kimi-coding",
    "kimi-cn": "kimi-coding-cn", "moonshot-cn": "kimi-coding-cn",
    "step": "stepfun", "stepfun-coding-plan": "stepfun",
    "arcee-ai": "arcee", "arceeai": "arcee",
    "gmi-cloud": "gmi", "gmicloud": "gmi",
    "actual-computer": "actual", "actualcomputer": "actual", "aci": "actual",
    "minimax-china": "minimax-cn", "minimax_cn": "minimax-cn",
    "minimax-portal": "minimax-oauth", "minimax-global": "minimax-oauth", "minimax_oauth": "minimax-oauth",
    "alibaba_coding": "alibaba-coding-plan", "alibaba-coding": "alibaba-coding-plan",
    "alibaba_coding_plan": "alibaba-coding-plan",
    "claude": "anthropic", "claude-code": "anthropic",
    "aigateway": "ai-gateway", "vercel": "ai-gateway", "vercel-ai-gateway": "ai-gateway",
    "opencode": "opencode-zen", "zen": "opencode-zen",
    "qwen-portal": "qwen-oauth", "qwen-cli": "qwen-oauth", "qwen-oauth": "qwen-oauth",
    "hf": "huggingface", "hugging-face": "huggingface", "huggingface-hub": "huggingface",
    "mimo": "xiaomi", "xiaomi-mimo": "xiaomi",
    "tencent": "tencent-tokenhub", "tokenhub": "tencent-tokenhub",
    "tencent-cloud": "tencent-tokenhub", "tencentmaas": "tencent-tokenhub",
    "tokenplan": "tencent-tokenplan", "tencent-lkeap": "tencent-tokenplan",
    "aws": "bedrock", "aws-bedrock": "bedrock", "amazon-bedrock": "bedrock", "amazon": "bedrock",
    "go": "opencode-go", "opencode-go-sub": "opencode-go",
    "kilo": "kilocode", "kilo-code": "kilocode", "kilo-gateway": "kilocode",
    "lmstudio": "lmstudio", "lm-studio": "lmstudio", "lm_studio": "lmstudio",
    "chatgpt": "openai-codex", "chatgpt-codex": "openai-codex",
    "local": "custom", "ollama": "custom", "vllm": "custom",
    "llamacpp": "custom", "llama.cpp": "custom", "llama-cpp": "custom",
    "ollama_cloud": "ollama-cloud",
}

# Local servers reached through ``custom``; capability probes still dispatch on these names.
LOCAL_SERVER_NAMES = frozenset({"ollama", "vllm", "llamacpp", "llama.cpp", "llama-cpp", "local"})


def canonical_id(name: object) -> str:
    """The canonical provider id for *name*: case- and whitespace-insensitive, idempotent.

    Built-in aliases first, then plugin-declared names and aliases for the bound profile home.
    Anything else (a named custom provider, ``auto``, ``custom:<name>``) is returned lowercased.
    """
    key = str(name or "").strip().lower()
    if not key:
        return ""
    target = BUILTIN_ALIASES.get(key)
    if target is not None:
        return target
    from providers import declared_name

    return declared_name(key) or key
