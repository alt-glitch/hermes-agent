"""Credential inventory for status. No sign-in, refresh, repair or pool reload."""

import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.auth.pool import FREE_TIER
from hermes.cli.commands.config.keys import mask_secret
from hermes.cli.commands.status import DIM
from hermes.core import paths
from hermes.core.endpoint import Endpoint
from hermes.model import AuthStore, CredentialState, inventory, providers
from hermes.model.credentials.login import LoginFailed, qwen
from hermes.model.credentials.login.nous import INFERENCE, PORTAL
from hermes.model.credentials.store import epoch

if TYPE_CHECKING:
    from hermes.cli.commands.status import TurnView
    from hermes.cli.commands.status.report import Report
    from hermes.core.home import Home


_KEYS = {
    "OpenRouter": ("OPENROUTER_API_KEY",), "OpenAI": ("OPENAI_API_KEY",),
    "Google / Gemini": ("GOOGLE_API_KEY", "GEMINI_API_KEY"), "DeepSeek": ("DEEPSEEK_API_KEY",),
    "xAI / Grok": ("XAI_API_KEY",), "NVIDIA NIM": ("NVIDIA_API_KEY",), "Z.AI / GLM": ("GLM_API_KEY",),
    "Kimi": ("KIMI_API_KEY",), "StepFun Step Plan": ("STEPFUN_API_KEY",), "MiniMax": ("MINIMAX_API_KEY",),
    "MiniMax-CN": ("MINIMAX_CN_API_KEY",), "DeepInfra": ("DEEPINFRA_API_KEY",), "Firecrawl": ("FIRECRAWL_API_KEY",),
    "Tavily": ("TAVILY_API_KEY",), "Perplexity": ("PERPLEXITY_API_KEY",), "Keenable": ("KEENABLE_API_KEY",),
    "Browser Use": ("BROWSER_USE_API_KEY",), "Browserbase": ("BROWSERBASE_API_KEY",), "FAL": ("FAL_KEY",),
    "ElevenLabs": ("ELEVENLABS_API_KEY",), "GitHub": ("GITHUB_TOKEN",),
    "Anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
}
_KEY_PROVIDERS = {
    "Z.AI / GLM": ("GLM_API_KEY", "ZAI_API_KEY", "Z_AI_API_KEY"),
    "Kimi / Moonshot": _KEYS["Kimi"], "StepFun Step Plan": _KEYS["StepFun Step Plan"],
    "MiniMax": _KEYS["MiniMax"], "MiniMax (China)": _KEYS["MiniMax-CN"], "DeepInfra": _KEYS["DeepInfra"],
}
_LOGIN_ERRORS = {
    "openai-codex": "No Codex credentials stored. Run `hermes auth add openai-codex --type oauth` to authenticate.",
    "xai-oauth": "No xAI OAuth credentials stored. Select xAI Grok OAuth (SuperGrok / Premium+) in `hermes model`.",
}


def _local_time(value: object) -> str:
    try:
        instant = epoch(value)
        if instant is not None:
            return datetime.datetime.fromtimestamp(instant, datetime.UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except (OverflowError, ValueError, OSError):
        pass
    return "(unknown)"


def _address(value: object) -> str:
    """Exclude userinfo, query parameters and fragments from status output."""
    try:
        if isinstance(value, str):
            return Endpoint.parse(value).url.partition("?")[0]
    except ValueError:
        pass
    return "(unknown)"


def accounts(out: Report, home: Home, view: TurnView) -> None:
    env = view.environ
    auth = AuthStore.at(home.path).read()
    catalog = inventory(home.path, view.config.data, env)
    pooled = {name for provider in providers() if any(row.secret or row.raw.get("agent_key")
                                                       for row in auth.rows(provider.id)) for name in provider.keys}

    def key(names: tuple[str, ...]) -> str:
        return next((env[name].strip() for name in names if env.get(name, "").strip()), "")

    out.section("API Keys")
    for label, names in _KEYS.items():
        value = key(names)
        if not value and pooled.intersection(names):
            out.row(label, True, "(auth pool)")
        else:
            out.row(label, bool(value), mask_secret(value, out.paint("(not set)", DIM)))

    out.section("Auth Providers")
    nous = auth.provider_state("nous") or {}
    login = bool(nous.get("access_token")) and nous.get("auth_method") != "anonymous"
    inference = bool(env.get("NOUS_API_KEY") or nous.get("agent_key"))
    free = nous.get("auth_method") == "anonymous" and nous.get("welcome_claim") is True
    if free:
        out.row("Nous Portal", True, FREE_TIER[0])
        out.detail("", FREE_TIER[1])
        if nous.get("inference_base_url"):
            out.detail("Inference:", _address(nous["inference_base_url"]))
    else:
        hint = "Nous inference key configured" if inference else "run: hermes portal"
        out.row("Nous Portal", login, "logged in" if login else f"not logged in ({hint})")
        if login:
            out.detail("Portal URL:", _address(nous.get("portal_base_url")))
        if inference:
            base = env.get("NOUS_INFERENCE_BASE_URL") or nous.get("inference_base_url") or INFERENCE
            out.detail("Inference:", _address(base))
        if login:
            out.detail("Access exp:", _local_time(nous.get("access_expires_at")))
        if login or inference:
            out.detail("Key exp:", _local_time(nous.get("agent_key_expires_at")))
        if login:
            out.detail("Refresh:", "yes" if nous.get("refresh_token") else "no")

    for provider, label in (("openai-codex", "OpenAI Codex"), ("qwen-oauth", "Qwen OAuth"),
                            ("minimax-oauth", "MiniMax OAuth"), ("xai-oauth", "xAI OAuth")):
        if provider == "qwen-oauth":
            _qwen(out, Path(paths.user_home(env) or home.path), view)
            continue
        state = auth.provider_state(provider) or {}
        account = catalog.get(provider)
        live = account is not None and (account.usable or account.state == CredentialState.COOLING)
        hint = "hermes auth add " + provider if provider != "openai-codex" else "hermes model"
        out.row(label, live, "logged in" if live else f"not logged in (run: {hint})")
        if provider == "minimax-oauth":
            if live:
                out.detail("Region:", state.get("region") or "global")
            if state.get("expires_at"):
                out.detail("Access exp:", _local_time(state["expires_at"]))
        else:
            source = auth.lender if auth.borrows(provider) and auth.lender else home.path
            out.detail("Auth file:", source / "auth.json")
            if state.get("last_refresh"):
                out.detail("Refreshed:", _local_time(state["last_refresh"]))
            if not live:
                out.detail("Error:", _LOGIN_ERRORS[provider])

    if (login or inference) and not free:
        out.section("Nous Tool Gateway")
        if login:
            out.lines.append(f"  This report cannot verify managed tool access. Check billing at {PORTAL}/billing.")
        else:
            out.lines.append("  Nous inference credentials are configured, but Hermes cannot verify your Nous Portal "
                             "paid access for managed web, image, TTS, STT, browser, and Modal tools. "
                             "Log in with `hermes model` to enable Portal-managed features. "
                             f"Billing and credits are managed at {PORTAL}/billing.")
    out.section("API-Key Providers")
    for label, names in _KEY_PROVIDERS.items():
        ready = bool(key(names) or pooled.intersection(names))
        out.row(label, ready, "configured" if ready else "not configured (run: hermes model)", width=16, gap=1)


def _qwen(out: Report, user: Path, view: TurnView) -> None:
    try:
        found = qwen.adopt(user, view.environ)
    except LoginFailed as error:
        out.row("Qwen OAuth", False, "not logged in (run: hermes model)")
        out.detail("Auth file:", qwen.path_of(user))
        out.detail("Error:", str(error))
        return
    out.row("Qwen OAuth", True, "logged in")
    out.detail("Auth file:", qwen.path_of(user))
    if expires := epoch(found.get("expires_at_ms")):
        try:
            out.detail("Access exp:", datetime.datetime.fromtimestamp(expires, datetime.UTC).isoformat())
        except (ValueError, OSError, OverflowError):
            out.detail("Access exp:", "(unknown)")
