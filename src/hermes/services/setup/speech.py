"""Shared credential and installation steps for the speech provider pickers."""

from hermes.core.endpoint import provider_id
from hermes.core.secret import Secret
from hermes.services.setup.changes import SetKey
from hermes.services.setup.current import Current
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import Keyed, Masked, SignedIn, SignIn, SignInFailed, env_name
from hermes.services.setup.wizard import choice, yes_no

_KEYS = {
    "elevenlabs": ("ElevenLabs", "ELEVENLABS_API_KEY"),
    "openai": ("OpenAI", "VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY"),
    "minimax": ("MiniMax", "MINIMAX_API_KEY", "MINIMAX_CN_API_KEY"),
    "mistral": ("Mistral", "MISTRAL_API_KEY"),
    "gemini": ("Gemini", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "xai": ("xAI", "XAI_API_KEY"),
    "deepinfra": ("DeepInfra", "DEEPINFRA_API_KEY"),
    "groq": ("Groq", "GROQ_API_KEY"),
}


def credentials(ctx: Ctx, files: Files, now: Current, provider: str, feature: str) -> Flow[bool]:
    """An explicit metered key wins over an xAI subscription. Keep the user's chat route."""
    label, *variables = _KEYS[provider]
    if any(now.value(name).strip() for name in variables):
        if provider == "xai":
            ctx.success(f"xAI {feature} will use your existing XAI_API_KEY (preferred over xAI Grok OAuth)")
        return True
    if provider == "xai":
        from hermes.tools import xai_access

        if xai_access.present({**now.environ, **now.env}, files.home):
            ctx.success(f"xAI {feature} will use your existing xAI credentials")
            return True
        ctx.say()
        method = yield from choice(ctx, f"How do you want xAI {feature} to authenticate?", (
            "Sign in with xAI Grok OAuth (SuperGrok / Premium+) — browser login",
            "Paste an xAI API key (console.x.ai)",
            "Skip → fallback to Edge TTS" if feature == "TTS" else "Skip"), 0, "speech.xai.auth")
        if method == 2:
            return False
        if method == 0:
            login = SignIn(provider_id("xai-oauth"), "xAI Grok OAuth", "hermes auth add xai-oauth",
                           activate_if_unset=False)
            result = yield from ask(login, "speech.xai.signin")
            if isinstance(result, SignInFailed):
                ctx.info(*result.lines)
                return False
            if isinstance(result, SignedIn) and result.provider == login.provider:
                ctx.success(f"Logged in — xAI {feature} will use these OAuth credentials")
                return True
            return False
    ctx.say()
    if provider == "gemini":
        ctx.info("Get a free API key at https://aistudio.google.com/app/apikey")
    suffix = "" if provider == "elevenlabs" else f" for {feature}"
    answer = yield from ask(Masked(f"{label} API key{suffix}: "), f"speech.key.{provider}")
    if not isinstance(answer, Keyed) or not answer.value.reveal().strip():
        return False
    files.apply(SetKey(env_name(variables[0]), Secret(answer.value.reveal().strip())))
    ctx.success(f"{label} {feature} API key saved")
    return True


def install(ctx: Ctx, extra: str, name: str, hint: str) -> Flow[bool]:
    """Install only after a positive choice. Preserve an explicit selection on unsupported hosts."""
    from pm import Extras, InstallError, Layout

    layout = Layout.resolve({**ctx.environ, "HERMES_HOME": str(ctx.home)})
    packages = Extras.load(layout) if (layout.checkout / "pyproject.toml").is_file() else None
    if packages and packages.available(extra):
        ctx.success(f"{name} is already installed")
        return True
    if packages is None or extra not in packages.declared or not packages.supported(extra):
        ctx.warning(f"{name} is not supported by this Python/platform. "
                    "Your provider selection is saved, but speech requires a supported engine.")
        return True
    ctx.info(None, hint, None)
    if not (yield from yes_no(f"Install {name} now?", True, f"speech.install.{extra}")):
        return False
    try:
        packages.ensure(extra)
    except (InstallError, ValueError, OSError):
        ctx.error(f"Failed to install {extra}. Retry with `hermes pm install --extra {extra}`.")
        return False
    ctx.success(f"{extra} installed. Restart Hermes to use it.")
    return True
