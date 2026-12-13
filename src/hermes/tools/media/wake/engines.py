"""Adapters from mono signed 16-bit 16 kHz PCM to the profile that heard its phrase."""

import importlib
import tempfile
from array import array
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core.scalars import parse_bool

if TYPE_CHECKING:
    from hermes.tools.media.stt import HomeSpeech
    from hermes.tools.media.wake import Plan


class WakeError(Exception):
    """A public diagnostic safe for the caller. Libraries may put keys or file names in errors."""


class Detector(Protocol):
    @property
    def frame_length(self) -> int: ...
    def match(self, block: bytes) -> str | None: ...


def detector(speech: HomeSpeech, plan: Plan, resources: ExitStack) -> Detector:
    name = plan.provider
    if name not in {"sherpa", "porcupine", "openwakeword"} or not speech.packages.supported(f"wake-{name}"):
        raise WakeError("Select a supported wake word provider in Settings.")
    if name == "porcupine" and not speech.environ.get("PORCUPINE_ACCESS_KEY", "").strip():
        raise WakeError("Porcupine needs PORCUPINE_ACCESS_KEY in this profile.")
    try:
        speech.packages.ensure(f"wake-{name}")
    except Exception:
        raise WakeError(f"Could not install the wake-{name} extra. Check the Hermes package manager.") from None
    threshold = min(1.0, max(0.0, float(plan.config.sensitivity)))
    try:
        if name == "porcupine":
            return _Porcupine(speech, plan, threshold, resources)
        if name == "sherpa":
            return _Sherpa(speech, plan, threshold, resources)
        return _OpenWakeWord(speech, plan, threshold, resources)
    except WakeError:
        raise
    except Exception:
        raise WakeError(f"Could not open the {name} detector. Check its model and settings.") from None


def _release(obj: Any, method: str) -> None:
    with suppress(Exception):
        getattr(obj, method)()


class _OpenWakeWord:
    frame_length = 1280

    def __init__(self, speech: HomeSpeech, plan: Plan, threshold: float, resources: ExitStack) -> None:
        runtime = importlib.import_module("pyopen_wakeword")
        ref = plan.config.openwakeword.model.strip()
        if ref.lower() in {"", "hey_hermes", "hey hermes", "hermes"}:
            ref = str(Path(__file__).with_name("hey_hermes.tflite"))
        self.features = runtime.OpenWakeWordFeatures.from_builtin()
        resources.callback(_release, self.features, "close")
        self.model = runtime.OpenWakeWord.from_model(ref)
        resources.callback(_release, self.model, "close")
        self.profile = speech.home.profile.name
        self.threshold = threshold
        self.required = min(10, max(1, int(plan.config.confirmation_frames)))
        self.count = 0

    def match(self, block: bytes) -> str | None:
        peak = max((score for vector in self.features.process_streaming(block)
                    for score in self.model.process_streaming(vector)), default=-1.0)
        self.count = self.count + 1 if peak >= self.threshold else 0
        return self.profile if self.count >= self.required else None


class _Porcupine:
    def __init__(self, speech: HomeSpeech, plan: Plan, threshold: float, resources: ExitStack) -> None:
        runtime = importlib.import_module("pvporcupine")
        keyword = plan.config.porcupine.keyword.strip() or "jarvis"
        access_key, sensitivities = speech.environ["PORCUPINE_ACCESS_KEY"].strip(), [1 - threshold]
        if keyword.lower().endswith(".ppn"):   # a keyword file the user trained
            self.model = runtime.create(access_key=access_key, sensitivities=sensitivities, keyword_paths=[keyword])
        else:
            self.model = runtime.create(access_key=access_key, sensitivities=sensitivities, keywords=[keyword])
        resources.callback(_release, self.model, "delete")
        self.frame_length = int(self.model.frame_length)
        self.profile = speech.home.profile.name

    def match(self, block: bytes) -> str | None:
        return self.profile if self.model.process(array("h", block)) >= 0 else None


_MODEL = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{_MODEL}.tar.bz2"


def _model_dir(speech: HomeSpeech, configured: str) -> Path:
    """Use a supplied directory or the profile cache. Publish a complete download in one step."""
    if configured:
        return Path(configured).expanduser()
    cache = speech.home.mkdir("cache", "wakewords")
    dest = cache / _MODEL
    if not (dest / "tokens.txt").is_file():
        import tarfile

        from hermes.tools.net import Http

        if (parse_bool(speech.environ.get("HERMES_DISABLE_LAZY_INSTALLS"), False)
                or not parse_bool(speech.config.get("security.allow_lazy_installs"), True)):
            raise WakeError("Set wake_word.sherpa.model_dir to a local Sherpa keyword model.")
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            archive = Path(directory) / "model.tar.bz2"
            Http(speech.environ).download(_URL, archive, max_bytes=32 * 1024 * 1024, timeout=60)
            with tarfile.open(archive, mode="r:bz2") as data:
                data.extractall(directory, filter="data")
            model = Path(directory) / _MODEL
            if not (model / "tokens.txt").is_file():
                raise WakeError("The downloaded Sherpa model has no vocabulary.")
            model.rename(dest)
    return dest


def _phrases(speech: HomeSpeech, plan: Plan) -> dict[str, str]:
    from hermes.core.config.store import ConfigStore, Unreadable
    from hermes.core.home import ProfileId

    result = {plan.phrase.upper(): speech.home.profile.name}
    if plan.config.profile_routing:
        profiles = speech.home.store
        for profile in (ProfileId.DEFAULT, *profiles.profiles()):
            if profile == speech.home.profile:
                continue
            with suppress(OSError, ValueError, Unreadable):
                cfg = ConfigStore(profiles.home(profile).path).load(lookup=lambda name: None).user.get("wake_word")
                if isinstance(cfg, dict) and parse_bool(cfg.get("enabled"), False):
                    phrase = str(cfg.get("phrase") or f"hey {profile.name}").strip().upper()
                    if phrase:
                        result.setdefault(phrase, profile.name)
    return result


class _Sherpa:
    frame_length = 1280

    def __init__(self, speech: HomeSpeech, plan: Plan, threshold: float, resources: ExitStack) -> None:
        sherpa = importlib.import_module("sherpa_onnx")
        self.np = importlib.import_module("numpy")
        model = _model_dir(speech, plan.config.sherpa.model_dir.strip())
        phrases = _phrases(speech, plan)
        tokens = str(model / "tokens.txt")
        rows = sherpa.text2token(list(phrases), tokens=tokens, tokens_type="bpe", bpe_model=str(model / "bpe.model"))
        folder = resources.enter_context(tempfile.TemporaryDirectory(prefix="hermes-kws-"))
        keywords = Path(folder) / "keywords.txt"
        self.profiles = {f"WAKE{i}": profile for i, profile in enumerate(phrases.values())}
        keywords.write_text("".join(f"{' '.join(map(str, row))} @{label}\n"
                                    for row, label in zip(rows, self.profiles, strict=True)), encoding="utf-8")
        parts = {name: str(next(iter(sorted(model.glob(f"{name}-*[!8].onnx")))))
                 for name in ("encoder", "decoder", "joiner")}
        self.model = sherpa.KeywordSpotter(tokens=tokens, keywords_file=str(keywords), num_threads=1,
                                           keywords_threshold=0.05 + 0.4 * threshold, encoder=parts["encoder"],
                                           decoder=parts["decoder"], joiner=parts["joiner"])
        self.stream = self.model.create_stream()

    def match(self, block: bytes) -> str | None:
        samples = self.np.frombuffer(block, dtype="<i2").astype(self.np.float32) / 32768.0
        self.stream.accept_waveform(16000, samples)
        while self.model.is_ready(self.stream):
            self.model.decode_stream(self.stream)
            if label := self.model.get_result(self.stream):
                return self.profiles.get(str(label))
        return None
