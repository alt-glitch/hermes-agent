"""Terminal-local controls for speech, transcription and hands-free activation."""

from typing import TYPE_CHECKING

from hermes.cli.repl.voice import Phase
from hermes.core.config.store import Config, Unreadable
from hermes.model import Cancel
from hermes.slash import Call, Host, Reply
from hermes.tools.media import stt
from hermes.tools.media.microphone import context

if TYPE_CHECKING:
    from hermes.cli.repl.slash_host import SlashHost


def _usage(call: Call[Host]) -> Reply:
    t, name = call.host.strings, call.command.name
    return Reply.say(t(f"cli.commands.{name}.unknown_subcommand", subcommand=call.args),
                     t(f"cli.commands.{name}.usage"))


def voice(call: Call[SlashHost]) -> Reply:
    speech, t = call.host.speech, call.host.strings
    action = call.args.strip().lower() or ("off" if speech.enabled or speech.phase is Phase.CHECKING else "on")
    if action == "on":
        return speech.enable()
    if action == "off":
        return speech.disable()
    if action == "tts":
        return speech.toggle_tts()
    if action != "status":
        return _usage(call)
    on, off = t("cli.voice.state_on"), t("cli.voice.state_off")
    recording = t("cli.voice.state_yes") if speech.phase is Phase.RECORDING else t("cli.shared.label_no")
    lines = [t("cli.voice.status_title"), t("cli.voice.label_mode", value=on if speech.enabled else off),
             t("cli.voice.label_tts", value=on if speech.tts else off),
             t("cli.voice.label_recording", value=recording), t("cli.voice.label_record_key", shortcut=speech.shortcut),
             t("cli.voice.label_requirements")]
    try:
        chat = speech.chat
        fixed = Config(chat.config) if chat.launch.options.ignore_user_config else None
        ctx = context(chat.home, chat.environ, Cancel(), fixed=fixed)
        provider = stt.Settings.of(ctx).configured_provider()
        lines.append("  STT: " + (provider or t("cli.voice.err_stt_provider")))
        device = on if ctx.packages.available("audio-io") else "hermes pm install --extra audio-io"
        lines.append("  PortAudio: " + device)
    except (OSError, ValueError, Unreadable):
        lines.append(t("cli.voice.err_audio_capture"))
    return Reply.say(*lines)


def wake(call: Call[SlashHost]) -> Reply:
    speech, t = call.host.speech, call.host.strings
    action = call.args.strip().lower() or ("off" if speech.wanted else "on")
    if action in {"on", "off"}:
        return speech.wake_toggle(action == "on")
    if action != "status":
        return _usage(call)
    state = "listening" if speech.phase is Phase.LISTENING else "paused" if speech.wanted else "off"
    wake = speech.wake
    new = t("cli.shared.label_yes" if wake.start_new_session else "cli.shared.label_no")
    return Reply.say(t("cli.voice.wake_status_title"), t("cli.voice.label_state", state=t("cli.voice.state_" + state)),
                     t("cli.voice.label_phrase", phrase=wake.phrase),
                     t("cli.voice.label_provider", provider=wake.provider),
                     t("cli.voice.label_surface", surface=wake.surface), t("cli.voice.label_new_session", value=new),
                     *(() if speech.wanted else (t("cli.voice.wake_enable_hint"),)))
