"""Which tool categories the Nous Tool Gateway serves for this profile, and which a direct key does (`main`'s
hermes_cli/nous_subscription.py `get_nous_subscription_features`), for `hermes portal info` and `portal tools`.

A category is managed by Nous when the account is entitled to the gateway (paid access, or a free tool pool that
covers the category: `nous_account.Account.entitled_for`), a Nous token is held, and the stored selection does not
pin a vendor (`<section>.provider: nous`, the legacy `use_gateway: true`, or nothing chosen yet). Otherwise a
direct credential or a local engine may make it active. Each row's words are `main`'s.
"""

import enum
import importlib.util
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.views import ModelSection
from hermes.model.nous_account import Account
from hermes.tools import runtime
from hermes.tools.browser import harness
from hermes.tools.media.image import managed_gateway
from hermes.tools.toolsets import Table, saved_list

_DEFAULT_PLATFORM_TOOLSETS = {"cli": "hermes-cli"}
_TRUE = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True, slots=True)
class _Spec:
    label: str
    included_by_default: bool
    coverage: str                                   # the free pool's category (`nous_account.COVERAGE`)
    selection: tuple[str, str] | None = None        # (config section, field) holding the stored choice


_SPECS: Mapping[str, _Spec] = {
    "web": _Spec("Web tools", True, "firecrawl", ("web", "backend")),
    "image_gen": _Spec("Image generation", True, "fal", ("image_gen", "provider")),
    "video_gen": _Spec("Video generation", False, "fal-video", ("video_gen", "provider")),
    "tts": _Spec("OpenAI TTS", True, "openai-audio", ("tts", "provider")),
    "stt": _Spec("Speech-to-text", True, "openai-audio", ("stt", "provider")),
    "browser": _Spec("Browser automation", True, "browser-use", ("browser", "cloud_provider")),
    "modal": _Spec("Modal execution", False, "modal"),
}
# kind -> (default provider, provider -> label)
_LABELS: Mapping[str, tuple[str, Mapping[str, str]]] = {
    "browser": ("local", {"browserbase": "Browserbase", "browser-use": "Browser Use", "firecrawl": "Firecrawl",
                          "local": "Local browser"}),
    "tts": ("edge", {"openai": "OpenAI TTS", "elevenlabs": "ElevenLabs", "edge": "Edge TTS", "xai": "xAI TTS",
                     "mistral": "Mistral Voxtral TTS", "neutts": "NeuTTS"}),
    "stt": ("local", {"openai": "OpenAI Whisper", "groq": "Groq Whisper", "mistral": "Mistral Voxtral Transcribe",
                      "local": "Local faster-whisper"}),
}


class ImagePartner(enum.StrEnum):
    FAL = "FAL"
    KREA = "Krea"
    PORTAL = "Nous Portal"


@dataclass(frozen=True, slots=True)
class Feature:
    key: str
    label: str
    included_by_default: bool
    available: bool
    active: bool
    managed_by_nous: bool
    direct_override: bool
    toolset_enabled: bool
    current_provider: str = ""
    explicit_configured: bool = False


@dataclass(frozen=True, slots=True)
class Features:
    subscribed: bool
    nous_auth_present: bool
    provider_is_nous: bool
    features: Mapping[str, Feature]
    account: Account

    def rows(self) -> list[Feature]:
        return [self.features[key] for key in _SPECS]


@dataclass(frozen=True, slots=True)
class Probes:
    """What this machine has, apart from config and keys: the browser harness, a Chromium the launcher can run,
    faster-whisper, a host-wide Modal login. `probe()` reads them; a test may state them."""

    browser_harness: bool
    chromium: bool
    faster_whisper: bool
    modal_login: bool


def probe(home: Path, environ: Mapping[str, str], config: Mapping[str, object]) -> Probes:
    browser = _section(config, "browser")
    try:
        chromium = runtime.chromium(home, environ, str(browser.get("executable_path") or "").strip()) is not None
    except runtime.Missing:
        chromium = False
    user = Path(environ.get("HOME") or "~").expanduser()
    return Probes(harness.available(), chromium, importlib.util.find_spec("faster_whisper") is not None,
                  (user / ".modal.toml").exists())


def _section(config: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = config.get(key)
    return value if isinstance(value, Mapping) else {}


def _norm(value: object, default: str = "") -> str:
    return str(value or default).strip().lower()


def _uses_gateway(section: Mapping[str, object]) -> bool:
    value = section.get("use_gateway")
    return value is True or (isinstance(value, str) and value.strip().lower() in _TRUE)


def _selected(section: Mapping[str, object], name: str) -> str | None:
    """The stored choice: "nous" for the managed one (or the legacy `use_gateway: true`), a vendor, or None."""
    if _uses_gateway(section):
        return "nous"
    value = section.get(name)
    return None if value is None else (str(value).strip().lower() or None)


def _toolset_enabled(table: Table, config: Mapping[str, object], key: str) -> bool:
    """Some platform's configured toolsets cover every tool of *key* (`main`'s `_toolset_enabled`)."""
    platforms = config.get("platform_toolsets")
    if not isinstance(platforms, Mapping) or not platforms:
        platforms = {"cli": [_DEFAULT_PLATFORM_TOOLSETS["cli"]]}
    wanted = table.resolve(key)
    if not wanted:
        return False
    for platform, raw in platforms.items():
        names = saved_list(raw) or [t for t in (_DEFAULT_PLATFORM_TOOLSETS.get(str(platform)),) if t]
        granted: set[str] = set()
        for name in names:
            if name:
                granted |= table.resolve(name)
        if wanted <= granted:
            return True
    return False


def image_partner(config: Mapping[str, object]) -> ImagePartner | None:
    """Who serves a managed image request for the stored choice (`main`'s `managed_image_partner`, read from the
    same decision the image tool dispatches by); None when a direct vendor owns it."""
    gateway = managed_gateway(_section(config, "image_gen"))
    return None if gateway is None else {"fal": ImagePartner.FAL, "krea": ImagePartner.KREA,
                                         "portal": ImagePartner.PORTAL}[gateway]


class _Inputs:
    """One computation's facts: the config, the keys, the account, the machine."""

    def __init__(self, config: Mapping[str, object], environ: Mapping[str, str], account: Account,
                 probes: Probes) -> None:
        self.config, self.environ, self.account, self.probes = config, environ, account, probes

    def key(self, *names: str) -> bool:
        return any(str(self.environ.get(name) or "").strip() for name in names)


def _feature(key: str, *, available: bool, active: bool, managed_by_nous: bool, toolset_enabled: bool,
             current_provider: str = "", explicit_configured: bool = False,
             direct_override: bool | None = None) -> Feature:
    """One row; a row active through anything but Nous is a direct override unless *direct_override* says."""
    spec = _SPECS[key]
    direct = active and not managed_by_nous if direct_override is None else direct_override
    return Feature(key, spec.label, spec.included_by_default, available, active, managed_by_nous, direct,
                   toolset_enabled, current_provider, explicit_configured)


def _web(i: _Inputs, enabled: bool, managed: bool, gateway: bool, direct_firecrawl: bool) -> Feature:
    web = _section(i.config, "web")
    backend, search, extract = (_norm(web.get(k)) for k in ("backend", "search_backend", "extract_backend"))
    if backend == "nous" or gateway:
        backend = "firecrawl"
    direct = {
        "exa": i.key("EXA_API_KEY") and not gateway,
        "firecrawl": direct_firecrawl,
        "parallel": i.key("PARALLEL_API_KEY") and not gateway,
        "tavily": (i.key("TAVILY_API_KEY") or "tavily" in {backend, search, extract}) and not gateway,
        "perplexity": i.key("PERPLEXITY_API_KEY") and not gateway,
        "searxng": i.key("SEARXNG_URL"),
    }
    managed_now = managed and ((backend == "firecrawl" and not direct_firecrawl) or "nous" in {search, extract})
    active = managed_now or direct.get(backend) or direct.get(search) or (
        extract in ("tavily", "perplexity") and direct[extract])
    return _feature("web", available=bool(managed or any(direct.values())), active=bool(enabled and active),
                    managed_by_nous=managed_now, toolset_enabled=enabled,
                    current_provider=backend or search or extract or "",
                    explicit_configured=bool(backend or search or extract))


def _fal(key: str, enabled: bool, direct: bool, managed: bool, selected: str | None) -> Feature:
    managed_now = enabled and managed and not direct
    if selected not in (None, "nous") or (selected is None and direct):
        label = "FAL"
    else:
        label = "Nous Subscription" if (managed_now or selected == "nous") else ""
    return _feature(key, available=bool(managed or direct), active=bool(enabled and (managed_now or direct)),
                    managed_by_nous=managed_now, toolset_enabled=enabled, current_provider=label,
                    explicit_configured=selected is not None or direct)


def _label(kind: str, current: str) -> str:
    default, names = _LABELS[kind]
    return names.get(current or default, current or names[default])


def _audio(i: _Inputs, enabled: bool, managed: Mapping[str, bool], selected: Mapping[str, str | None],
           gateway: Mapping[str, bool]) -> tuple[Feature, Feature]:
    def current(section: str, default: str) -> str:
        provider = _norm(_section(i.config, section).get("provider"), default)
        return "openai" if (provider == "nous" or gateway[section]) else (provider or default)

    tts_now, stt_now = current("tts", "edge"), current("stt", "local")
    audio_key = i.key("VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY")
    direct_tts, direct_stt = audio_key and not gateway["tts"], audio_key and not gateway["stt"]
    tts_available = bool({"edge": True, "neutts": True, "openai": managed["tts"] or direct_tts,
                          "elevenlabs": i.key("ELEVENLABS_API_KEY") and not gateway["tts"],
                          "mistral": i.key("MISTRAL_API_KEY")}.get(tts_now, False))
    tts = _feature("tts", available=tts_available, active=bool(enabled and tts_available),
                   managed_by_nous=enabled and tts_now == "openai" and managed["tts"] and not direct_tts,
                   toolset_enabled=enabled, current_provider=_label("tts", tts_now),
                   explicit_configured=selected["tts"] is not None and selected["tts"] != "edge")
    local = (i.key("HERMES_LOCAL_STT_COMMAND") or i.probes.faster_whisper) and not gateway["stt"]
    stt_available = bool({"local": local, "openai": managed["stt"] or direct_stt,
                          "groq": i.key("GROQ_API_KEY") and not gateway["stt"],
                          "mistral": i.key("MISTRAL_API_KEY") and not gateway["stt"]}.get(stt_now, False))
    # Speech-to-text is no model tool (the gateway transcribes each voice message): enabled whenever usable.
    stt = _feature("stt", available=stt_available, active=stt_available, toolset_enabled=True,
                   managed_by_nous=stt_now == "openai" and managed["stt"] and not direct_stt,
                   current_provider=_label("stt", stt_now), explicit_configured=selected["stt"] is not None)
    return tts, stt


def _browser(i: _Inputs, enabled: bool, managed: bool, gateway: bool, direct_firecrawl: bool) -> Feature:
    browser = _section(i.config, "browser")
    explicit = "cloud_provider" in browser
    provider = _norm(browser.get("cloud_provider") if explicit else None, "local") or "local"
    if provider == "nous" or gateway:
        provider = "browser-use"
    browserbase = i.key("BROWSERBASE_API_KEY") and i.key("BROWSERBASE_PROJECT_ID") and not gateway
    browser_use = i.key("BROWSER_USE_API_KEY") and not gateway
    local = i.probes.browser_harness
    runnable = local and (_norm(browser.get("engine"), "auto") == "lightpanda" or i.probes.chromium)
    browser_use_managed = bool(enabled and local and managed and not browser_use)
    if explicit:
        cloud = {"browserbase": local and browserbase, "browser-use": local and (managed or browser_use),
                 "firecrawl": local and direct_firecrawl}
        current = provider if provider in cloud else "local"
        available = bool(cloud.get(current, runnable))
        managed_now = browser_use_managed if current == "browser-use" else False
    elif managed or browser_use:
        current, available, managed_now = "browser-use", bool(local), browser_use_managed
    elif browserbase:
        current, available, managed_now = "browserbase", bool(local), False
    else:
        current, available, managed_now = "local", bool(runnable), False
    return _feature("browser", available=available, active=bool(enabled and available), managed_by_nous=managed_now,
                    toolset_enabled=enabled, current_provider=_label("browser", current), explicit_configured=explicit)


def _modal(i: _Inputs, enabled: bool, managed: bool, entitled: bool) -> Feature:
    terminal = _section(i.config, "terminal")
    backend = _norm(terminal.get("backend"), "local")
    mode = _norm(terminal.get("modal_mode"), "auto")
    mode = mode if mode in ("auto", "direct", "managed") else "auto"
    direct = (i.key("MODAL_TOKEN_ID") and i.key("MODAL_TOKEN_SECRET")) or i.probes.modal_login
    managed_ok = entitled and managed
    chosen = {"managed": "managed" if managed_ok else None, "direct": "direct" if direct else None}.get(
        mode, "managed" if managed_ok else "direct" if direct else None)
    is_modal = backend == "modal"
    selected = chosen if is_modal else None
    if not is_modal or selected in ("managed", "direct"):
        available, active = True, bool(enabled)
        managed_now = selected == "managed" and bool(enabled)
        direct_override = is_modal and selected == "direct" and bool(enabled)
    else:
        managed_now = direct_override = active = False
        available = bool({"managed": managed, "direct": direct}.get(mode, managed or direct))
    return _feature("modal", available=available, active=active, managed_by_nous=managed_now,
                    direct_override=direct_override, toolset_enabled=enabled,
                    current_provider="Modal" if is_modal else backend or "local", explicit_configured=is_modal)


def features(config: Mapping[str, object], environ: Mapping[str, str], account: Account, probes: Probes, *,
             gateway_ready: bool) -> Features:
    """Every category's state. *gateway_ready*: `main`'s `is_managed_tool_gateway_ready`, judged apart from
    *account*: a Nous token is held (or `TOOL_GATEWAY_USER_TOKEN` set) and the account, read again as it is
    stored now, is entitled (after a renewal that is the new token's own claims)."""
    i = _Inputs(config, environ, account, probes)
    provider_is_nous = _norm(ModelSection.of(config).provider) == "nous"
    signed_in = account.logged_in
    entitled = signed_in and account.tool_gateway_entitled
    table = Table.load()
    enabled = {key: _toolset_enabled(table, config, key)
               for key in ("web", "image_gen", "video_gen", "tts", "browser", "terminal")}
    selected = {key: _selected(_section(config, spec.selection[0]), spec.selection[1])
                for key, spec in _SPECS.items() if spec.selection}
    gateway = {key: value == "nous" for key, value in selected.items()}
    managed = {key: entitled and gateway_ready and account.entitled_for(spec.coverage)
               and (selected.get(key) is None or gateway.get(key, False)) for key, spec in _SPECS.items()}
    direct_firecrawl = i.key("FIRECRAWL_API_KEY", "FIRECRAWL_API_URL") and not gateway["web"]
    fal_key = i.key("FAL_KEY")
    tts, stt = _audio(i, enabled["tts"], managed, selected, gateway)
    rows = {
        "web": _web(i, enabled["web"], managed["web"], gateway["web"], direct_firecrawl),
        "image_gen": _fal("image_gen", enabled["image_gen"], fal_key and not gateway["image_gen"],
                          managed["image_gen"], selected["image_gen"]),
        "video_gen": _fal("video_gen", enabled["video_gen"], fal_key and not gateway["video_gen"],
                          managed["video_gen"], selected["video_gen"]),
        "tts": tts,
        "stt": stt,
        "browser": _browser(i, enabled["browser"], managed["browser"], gateway["browser"], direct_firecrawl),
        "modal": _modal(i, enabled["terminal"], managed["modal"], entitled),
    }
    return Features(provider_is_nous or signed_in, signed_in, provider_is_nous, rows, account)


def gateway_ready(account: Account, environ: Mapping[str, str], held_token: str) -> bool:
    """A token for the gateway (`TOOL_GATEWAY_USER_TOKEN`, else the login's) and an entitled account."""
    token = str(environ.get("TOOL_GATEWAY_USER_TOKEN") or "").strip() or held_token
    return bool(token) and account.logged_in and account.tool_gateway_entitled


__all__ = ["Feature", "Features", "ImagePartner", "Probes", "features", "gateway_ready", "image_partner", "probe"]
