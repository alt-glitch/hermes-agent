"""The verbs only a terminal client asks for.

`i18n.catalog`: the client's words in the profile's language, `main`'s TUI pack (`locales/<lang>.tui.yaml`), as
`main`'s TUI gateway serves it.

`skin.get`: the active skin's look (`display.skin`: the profile's `skins/<name>.yaml`, else a built-in, else the
default), as `main`'s TUI gateway sends it at start and on `skin.changed`.

`voice.record`: push-to-talk on this machine's microphone, as `main`'s TUI gateway records (`voice.record`): one
take at a time, ended by silence (`voice.silence_threshold`, `silence_duration`, `max_recording_seconds`) or by
`stop`, transcribed by the profile's provider; the client sends what was heard as a message. What `main` filters
before a message goes out is filtered here: a bare stop phrase (`voice.stop_phrases`) ends the voice chat, and a
phrase Whisper invents on silence or the last spoken reply heard back over the microphone within ten seconds is
silence (`speech/voice_mode_transcript.py`). `peek` reports the take's phase and partial words while it runs.

`voice.play`: a reply read aloud on this machine's speakers (the classic REPL's `/voice tts`); a take starting
silences it first, so the person can cut in (`main` #40010).

`system.battery`: this machine's battery for the status line (`display.battery`, `/battery`), as `main`'s
`agent/battery.py` reads it through psutil: a percent clamped to 0-100, whether it is plugged in, and the colour
bucket; anything unreadable (no battery, no sensor on this platform) is `available: false`, never an error.

`shell.exec`: the terminal's `!command`, as `main`'s TUI gateway runs it (`tui_gateway/methods_tools.py`
`shell.exec`): a person typed it, so it runs in a shell (pipes and redirects are the feature) in the terminal's
working directory, for at most 30 seconds, without the credentials this server holds; a command the
dangerous-command rules flag is refused with the rule's description (the agent runs those, with approval); what it
printed is masked for secrets before it crosses to the client and tailed to 4,000 and 2,000 characters.
"""

import math
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Literal

import psutil

from hermes.core import skins
from hermes.core.i18n import Strings
from hermes.core.redact import Mode, Redactor
from hermes.model import Cancel, Cancelled
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Fail
from hermes.tools.approval.detect import Context, scan
from hermes.tools.exec import child_environ
from hermes.tools.media import microphone
from hermes.tools.media.stt import hallucination, is_reply_echo, stop_phrase
from hermes.tools.media.stt.cache import LocalModels
from hermes.tools.media.tts import SynthesisError, section

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Call, Handlers

TIMEOUT_S = 30
_MASK = Mode(force=True, urls=True)


ECHO_WINDOW_S = 10.0   # a take this soon after a spoken reply may be that reply coming back over the microphone


class Microphone:
    """This machine's microphone and speakers: one take at a time, one spoken reply at a time, and what was said
    last (to tell the person's words from the speakers' echo). A barge take listens while the agent works and
    while its reply is read, and records only once the person starts talking; it does not hold the speakers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None
        self._take_cancel: Cancel | None = None
        self._phase: Literal["listening", "recording", "transcribing"] = "recording"
        self._partial = ""
        self._speech: Cancel | None = None
        self._speaker = threading.Lock()
        self._playing = threading.Event()   # a reply's audio is going out (the barge take's grace and threshold)
        self._said, self._said_at = "", -math.inf
        self._models = LocalModels()

    def record(self, call: Call[Services], params: m.VoiceRecord) -> m.Take:
        if params.action == "peek":
            with self._lock:
                live = self._stop is not None
                return m.Take(outcome=m.TakeLive(phase=self._phase if live else "idle",
                                                 partial=self._partial if live else ""))
        if params.action == "stop":
            with self._lock:
                running, listening = self._stop is not None, self._phase == "listening"
                if self._stop is not None:
                    self._stop.set()
                cancel = self._take_cancel if listening else None
            if cancel is not None:   # a barge take nobody spoke into: it ends with nothing heard
                cancel.set()
            return m.Take(outcome=m.TakeStopped(running=running))
        cancel = Cancel()
        with self._lock:
            if self._stop is not None:
                return m.Take(outcome=m.TakeBusy())
            stop, self._take_cancel = threading.Event(), cancel
            self._stop = stop
            self._phase, self._partial = ("listening" if params.barge else "recording"), ""
            playing = None if params.barge else self._speech
            if playing is not None:
                self._speech = None
        if playing is not None:  # the person cuts in: the reply stops before the microphone opens
            playing.set()
        try:
            return m.Take(outcome=self._take(call.services.home, stop, cancel, barge=params.barge))
        finally:
            with self._lock:
                self._stop = self._take_cancel = None

    def _take(self, home: Home, stop: threading.Event, cancel: Cancel, *, barge: bool) -> m.TakeOutcome:
        environ = config_files.environ(home)
        strings = Strings.for_profile(home.path, config_files.read(home).merged, environ)
        try:
            speech = microphone.context(home, environ, cancel)
            microphone.check(speech, strings)
            text = microphone.record(speech, self._models, stop, started=self._onset if barge else _nothing,
                                     partial=self._heard_so_far, processing=self._transcribing,
                                     monitor=self._playing if barge else None)
        except Cancelled:
            return m.TakeStopped(running=True)
        except microphone.AudioError as error:
            return m.TakeFailed(reason=str(error))
        text = text.strip()
        if text and stop_phrase(text, section(speech.config.data, "voice").get("stop_phrases", ["stop"])):
            return m.StopPhrase(text=text)
        with self._lock:
            said = self._said if time.monotonic() - self._said_at < ECHO_WINDOW_S else ""
        if not text or (said and is_reply_echo(text, said)) or (hallucination(text) and
                                                                 text.lower().rstrip(".!") != "bye"):
            return m.Silent()
        return m.Heard(text=text)

    def _onset(self) -> None:
        """A barge take heard the person start talking: it records now, and the reply being read stops."""
        with self._lock:
            self._phase = "recording"
            playing, self._speech = self._speech, None
        if playing is not None:
            playing.set()

    def _heard_so_far(self, text: str) -> None:
        with self._lock:
            self._partial = " ".join(text.split())

    def _transcribing(self) -> None:
        with self._lock:
            self._phase = "transcribing"

    def play(self, call: Call[Services], params: m.Play) -> m.Played:
        if params.action == "stop":
            with self._lock:
                playing, self._speech = self._speech, None
            if playing is not None:
                playing.set()
            return m.Played(outcome="stopped" if playing is not None else "played")
        cancel = Cancel()
        with self._lock:
            if self._stop is not None and self._phase != "listening":
                return m.Played(outcome="busy")
            before, self._speech = self._speech, cancel
            # heard back while it plays (and ten seconds after), it is the speakers, not the person
            self._said, self._said_at = params.text, math.inf
        if before is not None:  # a newer reply replaces the one still playing
            before.set()
        home = call.services.home
        try:
            with self._speaker:
                cancel.check()
                speech = microphone.context(home, config_files.environ(home), cancel)
                said = microphone.speak(speech, params.text, self._playing)
        except Cancelled:
            return m.Played(outcome="stopped")
        except (microphone.AudioError, SynthesisError) as error:
            return m.Played(outcome="failed", reason=str(error))
        finally:
            self._playing.clear()
            with self._lock:
                if self._speech is cancel:
                    self._speech = None
                self._said_at = time.monotonic()
        with self._lock:
            self._said = said or self._said
        return m.Played(outcome="played")


def _nothing(*_: object) -> None:
    """A take's progress nobody watches: the call answers when it ends."""


def register(handlers: Handlers[Services]) -> None:
    machine = Microphone()
    handlers.add(m.VOICE_RECORD)(machine.record)
    handlers.add(m.VOICE_PLAY)(machine.play)
    handlers.add(m.SKIN_GET)(skin)
    handlers.add(m.I18N_CATALOG)(catalog)
    handlers.add(m.SYSTEM_BATTERY)(battery)
    handlers.add(m.SHELL_EXEC)(shell_exec)


# A discharging battery's colour by its level, first bound that holds (main's _LEVEL_CATEGORIES).
_LEVELS: tuple[tuple[int, Literal["critical", "bad", "warn"]], ...] = ((10, "critical"), (20, "bad"), (50, "warn"))


def battery(call: Call[Services], params: m.Empty) -> m.Battery:
    try:
        reading = psutil.sensors_battery()
    except (AttributeError, OSError, RuntimeError):   # no sensor API on this platform or build
        reading = None
    if reading is None:
        return m.Battery(available=False)
    try:
        percent: int | None = max(0, min(100, round(float(reading.percent))))
    except (TypeError, ValueError, OverflowError):
        percent = None
    plugged = None if reading.power_plugged is None else bool(reading.power_plugged)
    return m.Battery(available=True, percent=percent, plugged=plugged, category=battery_category(percent, plugged))


def battery_category(percent: int | None, plugged: bool | None) -> Literal["good", "warn", "bad", "critical", "dim"]:
    """The read-out's colour: unknown is dim, on AC power the level is no concern, else by level."""
    if percent is None:
        return "dim"
    if plugged:
        return "good"
    return next((category for bound, category in _LEVELS if percent <= bound), "good")


def skin(call: Call[Services], params: m.Empty) -> m.SkinLook:
    home = call.services.home
    display = config_files.read(home).merged.get("display")
    name = display.get("skin") if isinstance(display, dict) else None
    look = skins.load(name if isinstance(name, str) and name else "default", home.path)
    return m.SkinLook(name=look.name, colors=look.colors, light_colors=look.light_colors, dark_colors=look.dark_colors,
                      branding=look.branding, tool_prefix=look.tool_prefix, banner_logo=look.banner_logo,
                      banner_hero=look.banner_hero)


def catalog(call: Call[Services], params: m.ReadCatalog) -> m.Catalog:
    home = call.services.home
    strings = Strings.for_profile(home.path, config_files.read(home).merged, config_files.environ(home))
    return m.Catalog(lang=strings.language, messages=strings.surface(params.surface))


def shell_exec(call: Call[Services], params: m.ShellExec) -> m.ShellResult:
    command = params.command.strip()
    environ = config_files.environ(call.services.home)
    found = scan(command, context=Context(home=environ.get("HOME", ""), hermes_home=str(call.services.home.path),
                                          cwd=params.cwd))
    if (hard := found.hardline) is not None:
        return m.ShellResult(outcome=m.ShellRefused(reason=hard.key, hardline=True))
    if (risky := found.primary) is not None:
        return m.ShellResult(outcome=m.ShellRefused(reason=risky.key, hardline=False))
    try:
        done = subprocess.run(command, shell=True, cwd=params.cwd or None, env=child_environ(environ),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        return m.ShellResult(outcome=m.ShellTimedOut(seconds=TIMEOUT_S))
    except OSError as error:  # the directory is gone or is not one
        raise Fail("invalid_params", f"cannot run in {params.cwd}: {error.strerror}", path="$.cwd") from None
    redactor = Redactor()
    return m.ShellResult(outcome=m.ShellRan(stdout=str(redactor.redact(done.stdout, _MASK))[-4000:],
                                            stderr=str(redactor.redact(done.stderr, _MASK))[-2000:],
                                            code=done.returncode))
