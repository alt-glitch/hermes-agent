"""The `stt` section and the environment, read once per transcription: the result type, which provider
runs (an explicit `stt.provider` is honoured, never silently swapped for a cloud one; unset means
autodetect local > groq > openai > mistral > xai > elevenlabs > deepinfra), models and language hints."""

import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core import platform
from hermes.core.scalars import parse_bool
from hermes.tools.media.tts import (
    AudioEndpoint,
    EndpointUnavailable,
    command_provider,
    env,
    openai_audio,
    section,
    selection,
)

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.model import Cancel
    from hermes.tools.media.tts.xai import Access
    from hermes.tools.registry.types import Provisioner

BUILTINS = frozenset({"local", "local_command", "groq", "openai", "mistral", "xai", "elevenlabs", "deepinfra"})
CLOUD = BUILTINS - {"local", "local_command"}
AUTODETECT = ("groq", "openai", "mistral", "xai", "elevenlabs", "deepinfra")
LOCAL_COMMAND_ENV = "HERMES_LOCAL_STT_COMMAND"
LANGUAGE_ENV = "HERMES_LOCAL_STT_LANGUAGE"
_MODELS = {
    "local": ("base", "tiny", "small", "medium", "large-v3", "turbo"),
    "groq": ("whisper-large-v3-turbo", "whisper-large-v3"),
    "openai": ("whisper-1", "gpt-4o-mini-transcribe", "gpt-4o-transcribe", "gpt-transcribe"),
    "mistral": ("voxtral-mini-latest", "voxtral-mini-2602"),
    "xai": ("grok-voice-transcribe-2.0", "grok-voice-transcribe-1.0"),
    "elevenlabs": ("scribe_v2", "scribe_v1"),
}
OPENAI_MODELS = frozenset(_MODELS["openai"])
GROQ_MODELS = frozenset(_MODELS["groq"])
RETIRED_GROQ = frozenset({"distil-whisper-large-v3-en"})
LOCAL_MODELS = _MODELS["local"]
_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")


def model_choices(name: str, environ: Mapping[str, str]) -> tuple[str, ...]:
    """Ordered model picker. Only DeepInfra needs its live catalog."""
    if name == "deepinfra":
        from hermes.model import Cancel
        from hermes.tools.media.tts.vendors import deepinfra_models

        return tuple(deepinfra_models(environ, Cancel(), "stt", env(environ, "DEEPINFRA_API_KEY")))
    return _MODELS.get(name, ())


class Speech(Protocol):
    """What a transcription reads; a `ToolContext` is one."""

    @property
    def config(self) -> Config: ...
    @property
    def environ(self) -> Mapping[str, str]: ...
    @property
    def home(self) -> Home: ...
    @property
    def packages(self) -> Provisioner: ...
    @property
    def cancel(self) -> Cancel: ...


@dataclass(frozen=True, slots=True)
class Transcript:
    """One transcription's outcome. `no_speech`: the audio held nothing to transcribe (not a failure to
    report loudly); `segments`: how many pieces a long recording was sent in."""

    success: bool
    transcript: str = ""
    provider: str | None = None
    error: str | None = None
    no_speech: bool = False
    error_type: str | None = None
    segments: int | None = None

    @classmethod
    def ok(cls, text: str, provider: str) -> Transcript:
        return cls(True, text, provider)

    @classmethod
    def failed(cls, error: str, provider: str | None = None, *, no_speech: bool = False,
               error_type: str | None = None) -> Transcript:
        return cls(False, "", provider, error, no_speech, error_type)

    def to_dict(self) -> dict[str, Any]:
        """The result dict callers and `main`'s consumers read, in `main`'s key order."""
        if self.success:
            out: dict[str, Any] = {"success": True, "transcript": self.transcript, "provider": self.provider}
            return {**out, "segments": self.segments} if self.segments is not None else out
        out = {"success": False, "transcript": "", "error": self.error}
        if self.no_speech:
            out["no_speech"] = True
        if self.provider is not None:
            out["provider"] = self.provider
        if self.error_type is not None:
            out["error_type"] = self.error_type
        return out


@dataclass(frozen=True, slots=True)
class Settings:
    """The `stt` section, the user's own config tree, the environment and the installed engines."""

    stt: Mapping[str, Any]
    user: Mapping[str, Any]
    environ: Mapping[str, str]
    packages: Provisioner
    home: Path | None = None

    @classmethod
    def of(cls, ctx: Speech) -> Settings:
        return cls(section(ctx.config.data, "stt"), ctx.config.user, ctx.environ, ctx.packages, ctx.home.path)

    def own(self, name: str) -> dict[str, Any]:
        return section(self.stt, name)

    def key(self, name: str) -> str:
        return env(self.environ, name)

    @property
    def enabled(self) -> bool:
        return parse_bool(self.stt.get("enabled", True), True)

    @property
    def faster_whisper(self) -> bool:
        return self.packages.available("stt-whisper")

    def configured_provider(self) -> str | None:
        """A usable built-in or configured command, without contacting a provider."""
        name = provider(self)
        if name in BUILTINS or command_provider(self.stt, name, BUILTINS | {"none"}) is not None:
            return name
        return None

    def language(self, name: str, *aliases: str) -> str | None:
        """`stt.<name>.language` (or an alias such as `language_code`), `stt.language`, then
        HERMES_LOCAL_STT_LANGUAGE; None lets the provider detect it."""
        own = self.own(name)
        found = [own.get(k) for k in ("language", *aliases)] + [self.stt.get("language"), self.key(LANGUAGE_ENV)]
        return next((c.strip() for c in found if isinstance(c, str) and c.strip()), None)

    def openai_endpoint(self) -> AudioEndpoint:
        return openai_audio("stt", self.own("openai"), selection(self.user, "stt"), self.environ,
                            self.key("STT_OPENAI_BASE_URL") or "https://api.openai.com/v1")

    def xai_endpoint(self, *, may_refresh: bool = True) -> Access | None:
        from hermes.tools.media.tts.xai import resolve

        override = self.own("xai").get("base_url") or self.key("XAI_STT_BASE_URL")
        return resolve(self.home, self.environ, override, may_refresh=may_refresh)


def local_command(settings: Settings) -> str | None:
    """The local whisper command template: HERMES_LOCAL_STT_COMMAND, else a `whisper` CLI found on disk."""
    if configured := settings.key(LOCAL_COMMAND_ENV):
        return configured
    binary = next((str(Path(d) / "whisper") for d in _BIN_DIRS if os.access(Path(d) / "whisper", os.X_OK)), None)
    binary = binary or platform.which("whisper", platform.Search.for_child(settings.environ, parent=settings.environ))
    if binary is None:
        return None
    return (f"{shlex.quote(binary)} {{input_path}} --model {{model}} --output_format txt "
            "--output_dir {output_dir} --language {language}")


def _cloud_ready(name: str, settings: Settings) -> bool:
    if name == "openai":
        try:
            settings.openai_endpoint()
        except EndpointUnavailable:
            return False
        return True
    if name == "mistral" and not (settings.packages.available("mistral") or
                                  settings.packages.available("mistralai")):
        return False  # main requires the optional SDK. It can also be installed independently.
    if name == "xai":
        return settings.xai_endpoint(may_refresh=False) is not None
    key = {"groq": "GROQ_API_KEY", "mistral": "MISTRAL_API_KEY",
           "elevenlabs": "ELEVENLABS_API_KEY", "deepinfra": "DEEPINFRA_API_KEY"}[name]
    return bool(settings.key(key))


def provider(settings: Settings) -> str:
    """The provider that runs, `none` when nothing can, or an unknown explicit name passed through (it
    may be a command provider)."""
    if not settings.enabled:
        return "none"
    local = "local" if settings.faster_whisper else ("local_command" if local_command(settings) else None)
    if "provider" not in settings.stt:
        return local or next((name for name in AUTODETECT if _cloud_ready(name, settings)), "none")
    chosen = str(settings.stt.get("provider") or "")
    chosen = "openai" if chosen.strip().lower() == "nous" else chosen
    if chosen == "local":
        return local or "none"
    if chosen == "local_command":
        return "local_command" if local_command(settings) else ("local" if settings.faster_whisper else "none")
    if chosen in CLOUD:
        return chosen if _cloud_ready(chosen, settings) else "none"
    return chosen


def model_for(name: str, settings: Settings, override: str | None) -> str:
    """The model a built-in provider uses: the caller's override, `stt.<provider>` config, the default."""
    if name in ("local", "local_command"):
        return local_model(override or settings.own("local").get("model", "base"))
    if override:
        return override
    environ = settings.environ
    defaults = {"groq": ("model", env(environ, "STT_GROQ_MODEL") or "whisper-large-v3-turbo", True),
                "openai": ("model", env(environ, "STT_OPENAI_MODEL") or "whisper-1", False),
                "mistral": ("model", env(environ, "STT_MISTRAL_MODEL") or "voxtral-mini-latest", False),
                "xai": ("model", "", True),
                "elevenlabs": ("model_id", env(environ, "STT_ELEVENLABS_MODEL") or "scribe_v2", False),
                "deepinfra": ("model", "", True)}
    key, default, blank_is_missing = defaults[name]
    own = settings.own(name)
    model = (own.get(key) or default) if blank_is_missing else own.get(key, default)
    return xai_model(model, environ) if name == "xai" else str(model or "")


def xai_model(model: Any, environ: Mapping[str, str]) -> str:
    """Always a named model (xAI moved its server default once): blank or the old `grok-stt` alias reads
    STT_XAI_MODEL, else the current default."""
    value = str(model or "").strip()
    if not value or value == "grok-stt":
        return env(environ, "STT_XAI_MODEL") or "grok-voice-transcribe-2.0"
    return value


def local_model(name: Any) -> str:
    """A faster-whisper size; a cloud-only name falls back to `base`."""
    value = str(name or "")
    if not value or value in OPENAI_MODELS | GROQ_MODELS | RETIRED_GROQ:
        return "base"
    return value


@dataclass(frozen=True, slots=True)
class HomeSpeech:
    """A `Speech` outside a tool call (the gateway's voice notes): the profile's config as it is on
    disk when made. Make one per transcription so a config edit applies to the next voice note."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    packages: Provisioner
    cancel: Cancel

    @classmethod
    def of(cls, home: Home, environ: Mapping[str, str], packages: Provisioner | None = None) -> HomeSpeech:
        from hermes.core.config.store import ConfigStore
        from hermes.model import Cancel
        from hermes.tools import packages as tool_packages

        config = ConfigStore(home.path).load(lookup=environ.get)
        return cls(home, environ, config, packages or tool_packages.for_home(home.path, environ), Cancel())
