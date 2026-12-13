"""The terminal's microphone and speakers.

Only the prompt thread mutates Voice. Each blocking job owns its own mailbox. A cancelled job loses
its mailbox at once, so even a slow native transcriber cannot submit into a different conversation.
"""

import queue
import sys
import threading
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import TYPE_CHECKING

from prompt_toolkit.keys import ALL_KEYS, KEY_ALIASES

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import VoiceSection, WakeWordSection
from hermes.core.owner import Background, Stop
from hermes.core.text import sanitize_display_text
from hermes.core.units import seconds
from hermes.model import Cancel
from hermes.slash import Reply, Tone

if TYPE_CHECKING:
    from hermes.cli.repl.conversation import Conversation
    from hermes.tools.media.stt.cache import LocalModels


def binding(raw: str) -> tuple[tuple[str, ...], str]:
    """A binding and the label advertising exactly that binding, pinned when the app starts."""
    default = (("c-b",), "Ctrl+B")
    parts = raw.lower().split("+")
    if len(parts) != 2:
        return default
    modifier, key = (piece.strip() for piece in parts)
    alt = modifier in ("alt", "opt", "option")
    if not alt and modifier not in ("ctrl", "control"):
        return default
    names = {"spc": "space", "return": "enter", "ret": "enter", "esc": "escape",
             "bs": "backspace", "del": "delete"}
    key = names.get(key, key)
    if key not in names.values() and not (len(key) == 1 and key.isascii() and key.isalpha()):
        return default
    if key in ("c", "d", "l") and (not alt or sys.platform == "darwin"):
        return default
    if alt:
        return ("escape", " " if key == "space" else key), "Alt+" + key.capitalize()
    chord = "c-" + key
    if chord not in ALL_KEYS and chord not in KEY_ALIASES:
        return default
    return (chord,), "Ctrl+" + key.capitalize()


class Phase(Enum):
    CHECKING = auto()
    ARMING = auto()
    LISTENING = auto()
    RECORDING = auto()
    TRANSCRIBING = auto()
    SPEAKING = auto()
    MONITORING = auto()


@dataclass
class _Job:
    phase: Phase
    cancel: Cancel = field(default_factory=Cancel)
    stop: threading.Event = field(default_factory=threading.Event)
    events: queue.SimpleQueue[tuple[str, str]] = field(default_factory=queue.SimpleQueue)
    playing: threading.Event = field(default_factory=threading.Event)
    interjection: bool = False


@dataclass
class Update:
    reply: Reply = field(default_factory=Reply)
    submit: str = ""
    draft: str = ""
    wake: bool = False
    interrupt: bool = False


class Voice:
    def __init__(self, chat: Conversation) -> None:
        self.chat = chat
        self.t = chat.strings
        self.cfg = VoiceSection.of(chat.config)
        self.wake = WakeWordSection.of(chat.config)
        self.keys, self.shortcut = binding(self.cfg.record_key)
        self.enabled = self.tts = self.continuous = False
        self.wanted = self.wake.enabled and self.wake.surface.strip().lower() in {"", "auto", "cli", "tui"}
        self._announce = False
        self._once = False
        self._saved = self.wake.enabled
        self._echo = ""
        self._played = 0.0
        self._empty = 0
        self._partial = ""
        self._job: _Job | None = None
        self._monitor: _Job | None = None
        self._device = threading.Lock()
        self._speaker = threading.Lock()
        self._models: LocalModels | None = None
        self._workers = Background("hermes-audio")

    @property
    def phase(self) -> Phase | None:
        return self._job.phase if self._job else None

    @property
    def listening(self) -> bool:
        return self.phase in (Phase.ARMING, Phase.LISTENING)

    @property
    def visible(self) -> bool:
        return self.enabled or self._job is not None

    @property
    def interjecting(self) -> bool:
        return bool(self._job and self._job.interjection)

    def hint(self) -> str:
        t = self.t
        if self.phase is Phase.RECORDING:
            return f"{t('cli.status_bar.voice_rec_stop_hint', shortcut=self.shortcut)}  {self._partial}"
        if self.phase is Phase.TRANSCRIBING:
            return t("cli.status_bar.voice_transcribing")
        if self.phase is Phase.SPEAKING:
            return f"◉ {t('cli.voice.label_tts', value=t('cli.voice.state_on')).strip()}  ·  Ctrl+C"
        if self.phase is Phase.CHECKING:
            return t("cli.voice.label_requirements") + " …"
        if self.phase is Phase.ARMING:
            return t("cli.voice.wake_status_title") + " …"
        wake = t("cli.voice.wake_listening") if self.phase is Phase.LISTENING else ""
        voice = t("cli.status_bar.voice_mode_hint", shortcut=self.shortcut,
                  tts=t("cli.status_bar.voice_tts_on") if self.tts else "",
                  cont=t("cli.status_bar.voice_continuous") if self.continuous else "") if self.enabled else ""
        return "  ·  ".join(part for part in (voice, wake) if part)

    def _run(self, shutdown: Stop, job: _Job, answer: str) -> None:
        # Loading media and PM on the first audio worker keeps them out of prompt startup.
        from hermes.core.config.store import Config
        from hermes.tools.media import microphone as audio
        from hermes.tools.media.stt.cache import LocalModels
        from hermes.tools.media.tts import SynthesisError
        from hermes.tools.media.wake import WakeError

        def post(name: str, text: str = "") -> None:
            job.events.put((name, sanitize_display_text(text)))

        try:
            with self._speaker if job.phase is Phase.SPEAKING else self._device:
                if shutdown.stopped:
                    return
                job.cancel.check()
                fixed = Config(self.chat.config) if self.chat.launch.options.ignore_user_config else None
                ctx = audio.context(self.chat.home, self.chat.environ, job.cancel, fixed=fixed)
                job.cancel.check()
                if job.phase is Phase.ARMING:
                    result = audio.listen(ctx, lambda phrase: post("armed", phrase))
                elif job.phase is Phase.CHECKING:
                    result = audio.check(ctx, self.chat.strings)
                elif job.phase is Phase.SPEAKING:
                    result = audio.speak(ctx, answer, job.playing)
                else:
                    if self._models is None:
                        self._models = LocalModels()
                    monitor = job.playing if job.phase is Phase.MONITORING else None
                    result = audio.record(ctx, self._models, job.stop, lambda: post("started"),
                                          lambda text: post("partial", text), lambda: post("processing"), monitor)
            post("done", result)
        except (audio.AudioError, SynthesisError, WakeError) as error:
            post("error", str(error))
        except Exception as error:  # Third-party exceptions can contain credentials or the provider command.
            post("error", type(error).__name__)

    def _start(self, phase: Phase, answer: str = "") -> None:
        self._cancel()
        self._job = _Job(phase)
        if phase is Phase.SPEAKING and self._monitor:
            self._job.playing = self._monitor.playing
        self._launch(self._job, answer)

    def _launch(self, job: _Job, answer: str = "") -> None:
        self._workers.thread(job.phase.name.lower(), self._run, job, answer)

    def _cancel(self) -> None:
        if self._job:
            self._job.cancel.set()
        self._job = None
        self._partial = ""

    def _stop_monitor(self) -> None:
        if self._monitor:
            self._monitor.cancel.set()
            self._monitor = None

    def interrupt(self) -> bool:
        """Ctrl+C cancels an active take. A background wake listener never traps the exit key."""
        active = self._job is not None and not self.listening
        self._cancel()
        self._stop_monitor()
        self.continuous = self._once = False
        return active

    def close(self) -> None:
        self.interrupt()
        self.wanted = self.continuous = False
        self._workers.close(timeout=seconds(2))
        if self._models:
            self._models.close()

    def enable(self) -> Reply:
        if self.enabled or self.phase is Phase.CHECKING:
            return Reply.say(self.t("cli.voice.already_enabled"))
        self._start(Phase.CHECKING)
        return Reply()

    def disable(self) -> Reply:
        self.interrupt()
        self.tts = self.enabled = False
        return Reply.say(self.t("cli.voice.disabled"))

    def toggle_tts(self) -> Reply:
        if not self.enabled:
            return Reply.say(self.t("cli.voice.enable_first_hint"))
        self.tts = not self.tts
        if self.phase is Phase.SPEAKING:
            self._cancel()
            self._stop_monitor()
        status = self.t("cli.shared.label_enabled" if self.tts else "cli.shared.label_disabled")
        return Reply.say(self.t("cli.voice.tts_status", status=status))

    def _persist(self, enabled: bool) -> tuple[str, ...]:
        if enabled == self._saved:
            return ()
        try:
            ConfigStore(self.chat.home.path).set(("wake_word", "enabled"), enabled)
        except (OSError, ValueError, Unreadable):
            return ("Could not save wake_word.enabled in config.yaml.",)
        self._saved = enabled
        return (self.t("cli.commands.wake.enabled_in_config" if enabled else "cli.commands.wake.disabled_in_config"),)

    def wake_toggle(self, enabled: bool) -> Reply:
        was = self.wanted
        self.wanted = enabled
        if enabled:
            self._announce = True
            if self.phase is Phase.LISTENING:
                self._announce = False
                return Reply.say(self.t("cli.voice.wake_already"), *self._persist(True))
            return Reply.say(self.t("cli.voice.wake_installing"))
        if self.listening:
            self._cancel()
        self._announce = False
        return Reply.say(self.t("cli.voice.wake_stopped" if was else "cli.voice.wake_not_running"),
                         *self._persist(False))

    def wake_capture(self) -> None:
        """Wait for the session opener before recording the wake utterance."""
        self._once = True

    def record(self, *, busy: bool) -> None:
        self._stop_monitor()
        if self._job and self.phase is Phase.RECORDING:
            self.continuous = False
            self._job.stop.set()
        elif busy or self.phase is Phase.TRANSCRIBING:
            self.continuous = False
        elif self.enabled:
            self.continuous = self.cfg.submit_mode != "draft"
            self._empty = 0
            self._start(Phase.RECORDING)

    def submitted(self) -> None:
        if self.continuous and self.cfg.barge_in:
            self._monitor = _Job(Phase.MONITORING)
            self._launch(self._monitor)

    def answered(self, text: str, *, spoken: bool) -> None:
        if self.interjecting:
            return
        if self.tts and text and (spoken or self.cfg.auto_tts_mode != "voice_only"):
            from hermes.tools.media.tts import spoken_text

            self._echo = spoken_text(text)
            self._start(Phase.SPEAKING, text)
        else:
            self._stop_monitor()

    def stop_phrase(self, text: str, *, typed: bool) -> Reply | None:
        clean = text.strip().lower().strip(".,!?;: \t\n\"'")
        if not self.enabled or not clean or not any(str(p).strip().lower() == clean for p in self.cfg.stop_phrases):
            return None
        self.disable()
        return Reply.say(self.t("cli.voice.stop_phrase_typed" if typed else "cli.voice.stop_phrase"),
                         self.t("cli.voice.disabled"))

    def _heard(self, text: str) -> Update:
        from hermes.tools.media.stt import hallucination, is_reply_echo

        if stopped := self.stop_phrase(text, typed=False):
            return Update(stopped)
        echo = time.monotonic() - self._played < 10 and is_reply_echo(text, self._echo)
        if echo or (hallucination(text) and text.lower().rstrip(".!") != "bye"):
            self._empty += 1
            if self._empty >= 3 and self.continuous:
                self.continuous = False
                return Update(Reply.say(self.t("cli.voice.no_speech_stop")))
            return Update(Reply.say(self.t("cli.voice.echo_ignored" if echo else "cli.voice.no_speech")))
        self._empty = 0
        return Update(draft=text) if self.cfg.submit_mode == "draft" else Update(submit=text)

    def _done(self, phase: Phase, text: str) -> Update:
        t = self.t
        if phase is Phase.CHECKING:
            self.enabled, self.tts = True, self.cfg.auto_tts
            suffix = t("cli.voice.tts_enabled_suffix") if self.tts else ""
            stops = self.cfg.stop_phrases
            stop = (f'Say "{stops[0]}" to end the voice chat.',) if stops else ()
            return Update(Reply.say(t("cli.voice.enabled", tts_status=suffix),
                                    t("cli.voice.record_key_hint", shortcut=self.shortcut), *stop,
                                    t("cli.voice.tts_toggle_hint"), t("cli.voice.disable_hint")))
        if phase is Phase.LISTENING:
            if text != self.chat.home.profile.name:
                return Update(Reply.say(t("cli.voice.wake_profile_hint", profile=text)))
            if not self.enabled:
                self.enabled, self.tts = True, self.cfg.auto_tts
            return Update(Reply.say(t("cli.voice.wake_detected")), wake=True)
        if phase is Phase.SPEAKING:
            self._stop_monitor()
            self._echo, self._played = text, time.monotonic()
            return Update()
        return self._heard(text)

    def poll(self, *, ready: bool, blocked: bool = False) -> Update | None:
        """Only a settled, unprompted session can accept speech or rearm continuous capture."""
        if blocked:
            self._stop_monitor()
            if self.interjecting:
                self.interrupt()
        monitor = self._monitor
        if monitor and not monitor.events.empty():
            kind, _ = monitor.events.get_nowait()
            self._monitor = None
            if kind == "started":
                if monitor.playing.is_set():
                    self._played = time.monotonic()
                self._cancel()
                self._job = monitor
                monitor.phase = Phase.RECORDING
                monitor.interjection = True
                return Update(Reply.say(self.t("cli.voice.interjection")), interrupt=True)
            # A device without full duplex can still play the response and rearm.
        job = self._job
        if not ready and self.interjecting:
            return None
        if not ready and job and job.phase is not Phase.CHECKING:
            self._cancel()
            return Update()
        if not job:
            if ready and (self.continuous or self._once):
                self._once = False
                self._start(Phase.RECORDING)
            elif ready and self.wanted:
                self._start(Phase.ARMING)
            else:
                return None
            return Update()
        try:
            kind, text = job.events.get_nowait()
        except queue.Empty:
            return None
        phase = job.phase
        if kind == "armed":
            job.phase = Phase.LISTENING
            if self._announce:
                self._announce = False
                return Update(Reply.say(self.t("cli.voice.wake_listening"),
                                        self.t("cli.voice.wake_listening_hint", phrase=text), *self._persist(True)))
        elif kind == "partial":
            self._partial = " ".join(text.split())
        elif kind == "processing":
            job.phase = Phase.TRANSCRIBING
        elif kind == "done":
            self._job, self._partial = None, ""
            return self._done(phase, text)
        elif kind == "error":
            self._stop_monitor()
            if self.listening:
                self.wanted = self._announce = False
            self._job, self._partial, self.continuous = None, "", False
            key = {Phase.CHECKING: "processing_error", Phase.ARMING: "wake_start_failed",
                   Phase.LISTENING: "wake_unavailable", Phase.SPEAKING: "tts_failed",
                   Phase.TRANSCRIBING: "transcription_failed", Phase.RECORDING: "processing_error"}[phase]
            return Update(Reply.say(self.t("cli.voice." + key, error=text), tone=Tone.ERROR))
        return Update()

