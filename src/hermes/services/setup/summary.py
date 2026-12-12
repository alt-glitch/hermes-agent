"""The Tool Availability Summary that ends a full or Blank Slate setup: one row per tool category, with
what is missing for the ones that do not work yet.

`main`'s category rows and words, judged by this build's own availability checks (each tool's
`available` check from the tools registry, as `hermes doctor` judges them) and by the keys in `.env`
and the environment; voice rows follow the configured provider as `main` does.
"""

import importlib.util
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.services.setup.flow import Ctx
from hermes.services.setup.steps import Tone

if TYPE_CHECKING:
    from hermes.core.config.store import ConfigStore
    from hermes.tools import SurfaceContext

_WEB_MISSING = ("EXA_API_KEY, PARALLEL_API_KEY, FIRECRAWL_API_KEY/FIRECRAWL_API_URL, TAVILY_API_KEY, "
                "PERPLEXITY_API_KEY, KEENABLE_API_KEY, or SEARXNG_URL")
_BROWSER_MISSING = "Chromium (run 'hermes pm install chromium'), or configure Browser Use or Browserbase"
# provider -> (label, keys: any one set means available); a local engine is (label, module, hint)
_TTS: Mapping[str, tuple[str, tuple[str, ...]] | tuple[str, str, str]] = {
    "elevenlabs": ("ElevenLabs", ("ELEVENLABS_API_KEY",)),
    "openai": ("OpenAI", ("VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY")),
    "minimax": ("MiniMax", ("MINIMAX_API_KEY",)), "mistral": ("Mistral Voxtral", ("MISTRAL_API_KEY",)),
    "gemini": ("Google Gemini", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "neutts": ("NeuTTS", "neutts", "run 'hermes setup tts'"),
    "kittentts": ("KittenTTS", "kittentts", "run 'hermes setup tts'"),
}
_TTS_DEFAULT = ("Edge TTS", ())
_STT: Mapping[str, tuple[str, tuple[str, ...]] | tuple[str, str, str]] = {
    "openai": ("OpenAI", ("VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY")), "groq": ("Groq Whisper", ("GROQ_API_KEY",)),
    "elevenlabs": ("ElevenLabs Scribe", ("ELEVENLABS_API_KEY",)), "xai": ("xAI", ()),
    "deepinfra": ("DeepInfra", ("DEEPINFRA_API_KEY",)),
}
_STT_DEFAULT = ("Local Whisper", "faster_whisper", "run 'hermes tools' → Speech-to-Text")


@dataclass(frozen=True, slots=True)
class Row:
    name: str
    available: bool
    missing: str = ""


def _voice(kind: str, provider: str, rows: Mapping[str, tuple[str, tuple[str, ...]] | tuple[str, str, str]],
           default: tuple[str, tuple[str, ...]] | tuple[str, str, str], keys: Mapping[str, str]) -> Row:
    """A keyed provider without its key falls back to the default row, as the runtime does."""
    row = rows.get(provider, default)
    if len(row) == 2 and row[1] and not any(keys.get(k) for k in row[1]):
        row = default
    if len(row) == 2:
        return Row(f"{kind} ({row[0]})", True)
    label, module, hint = row
    if importlib.util.find_spec(module) is not None:
        return Row(f"{kind} ({label}{' local' if kind == 'Text-to-Speech' else ''})", True)
    return Row(f"{kind} ({label} — not installed)", False, hint)


def _groups(store: ConfigStore, keys: Mapping[str, str]) -> tuple[SurfaceContext, dict[str, bool]]:
    """Toolset -> whether any of its tools is available here (the registry's own checks)."""
    from hermes.tools import SurfaceContext
    from hermes.tools.registry import load
    from hermes.tools.registry.types import resolve_ref

    config = store.load(lookup=keys.get)
    model = config.get("model")
    model = model if isinstance(model, Mapping) else {}
    ctx = SurfaceContext(platform="cli", model=str(model.get("default") or ""),
                         provider=str(model.get("provider") or ""), oneshot=False, config=config,
                         environ={"HERMES_INTERACTIVE": "1", **keys, "HERMES_HOME": str(store.root)})
    verdicts: dict[object, bool] = {}
    groups: dict[str, bool] = {}
    for spec in load().values():
        if spec.toolset not in {"vision", "browser"}:
            continue
        if spec.available is not None and spec.available not in verdicts:
            try:
                verdicts[spec.available] = bool(resolve_ref(spec.available)(ctx))
            except Exception:  # a check that cannot run here counts as "not available"
                verdicts[spec.available] = False
        up = spec.available is None or verdicts[spec.available]
        groups[spec.toolset] = groups.get(spec.toolset, False) or up
    return ctx, groups


_MEDIA = {"xai": "xAI", "openrouter": "OpenRouter", "deepinfra": "DeepInfra", "openai": "OpenAI",
          "openai-codex": "OpenAI Codex", "krea": "Krea", "meta-ai": "Meta", "fal": "FAL"}


def _media(ctx: SurfaceContext, store: ConfigStore) -> list[Row]:
    """Show locally available backends, including those the user can select in hermes tools."""
    from hermes.tools.specs.media import image_provider_available, login_present
    from hermes.tools.specs.video_capabilities import providers

    if login_present(store.root, "nous") and not ctx.environ.get("FAL_KEY"):
        image = Row("Image Generation (Nous subscription)", True)
    elif image_provider_available(ctx, "fal"):
        image = Row("Image Generation", True)
    else:
        label = next((label for name, label in _MEDIA.items() if image_provider_available(ctx, name)), "")
        image = (Row(f"Image Generation ({label})", True) if label
                 else Row("Image Generation", False, "FAL_KEY or OPENAI_API_KEY"))
    candidates = providers(ctx.config.data, ctx.environ, store.root)
    if not candidates:
        return [image]
    selected = ctx.config.get("video_gen.provider")
    video = selected if selected in candidates else candidates[0]
    label = "FAL via Nous subscription" if video == "fal" and not ctx.environ.get("FAL_KEY") else _MEDIA[video]
    return [image, Row(f"Video Generation ({label})", True)]


def rows(store: ConfigStore, tree: Mapping[str, object], keys: Mapping[str, str]) -> list[Row]:
    from hermes.tools.specs.web import web_available

    surface, groups = _groups(store, keys)

    def section(name: str) -> Mapping[str, object]:
        value = tree.get(name)
        return value if isinstance(value, Mapping) else {}

    out = [
        Row("Vision (image analysis)", groups.get("vision", False), "run 'hermes setup' to configure"),
        # Setup reports configured web providers. The implicit keyless fallback remains callable.
        Row("Web Search & Extract", web_available(surface, implicit=False), _WEB_MISSING),
        Row("Browser Automation (Local browser)" if groups.get("browser") else "Browser Automation",
            groups.get("browser", False), _BROWSER_MISSING),
        *_media(surface, store),
        _voice("Text-to-Speech", str(section("tts").get("provider") or "edge"), _TTS, _TTS_DEFAULT, keys),
        _voice("Speech-to-Text", str(section("stt").get("provider") or "local"), _STT, _STT_DEFAULT, keys),
    ]
    if section("terminal").get("backend") == "modal":
        direct = bool(keys.get("MODAL_TOKEN_ID") and keys.get("MODAL_TOKEN_SECRET"))
        out.append(Row("Modal Execution (direct Modal)" if direct else "Modal Execution", direct,
                       "run 'hermes setup terminal'"))
    github = bool(keys.get("GITHUB_TOKEN"))
    out.append(Row("Skills Hub (GitHub)", github, "GITHUB_TOKEN"))
    out += [Row("Terminal/Commands", True), Row("Task Planning (todo)", True), Row("Skills (view, create, edit)", True)]
    return out


def say(ctx: Ctx, store: ConfigStore, tree: Mapping[str, object], keys: Mapping[str, str], home_label: str) -> None:
    """`main`'s block: the header, "N/M tool categories available:", a row each, the warning."""
    listed = rows(store, tree, keys)
    ctx.say()
    ctx.header("Tool Availability Summary")
    up = sum(1 for row in listed if row.available)
    ctx.info(f"{up}/{len(listed)} tool categories available:", None)
    for row in listed:
        ctx.say(f"   ✓ {row.name}" if row.available else f"   ✗ {row.name} (missing {row.missing})")
    ctx.say()
    if up < len(listed):
        ctx.say("⚠ Some tools are disabled. Run 'hermes setup tools' to configure them,", Tone.WARNING)
        ctx.say(f"⚠ or edit {home_label}/.env directly to add the missing API keys.", Tone.WARNING)
        ctx.say()
