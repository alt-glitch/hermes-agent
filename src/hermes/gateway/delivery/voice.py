"""Per-bot chat voice preferences and spoken copies of successful gateway answers."""

import asyncio
import logging
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core import fs
from hermes.core.config.store import Unreadable
from hermes.core.config.views import VoiceSection
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.core.json import JsonObject, NotJson, parse_object
from hermes.core.media_delivery import Policy
from hermes.core.scalars import parse_bool
from hermes.gateway.adapter import HearsVoice, Joined, JoinFailed, JoinRefusal, VoiceChannels, VoiceInfo
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.inbound import media
from hermes.gateway.types import ChatRef, MediaKind, Outbound, Outcome, OutFile, ReplyTarget, UserId
from hermes.rpc.types import Message
from hermes.tools.media.stt import HomeSpeech
from hermes.tools.media.tts import SynthesisError, voice_files
from hermes.tools.registry import tool_search

log = logging.getLogger("hermes.gateway.voice")
_REFUSALS = {JoinRefusal.GUILD_ONLY: "guild_only", JoinRefusal.NOT_IN_VOICE: "not_in_voice",
             JoinRefusal.PERMISSIONS: "join_permissions"}


def speech(home: Home, environ: Mapping[str, str]) -> HomeSpeech:
    """The routed profile's provider settings, including optional local speech backends."""
    return HomeSpeech.of(home, environ)


@dataclass(frozen=True, slots=True)
class ChatVoice:
    """Owned by the receiving adapter, including when a different profile answers its chats."""

    home: Home
    labels: Strings
    default: str = "off"

    @classmethod
    def of(cls, home: Home, environ: Mapping[str, str], config: Mapping[str, object]) -> ChatVoice:
        voice = VoiceSection.of(config)
        enabled = "voice_only" if str(voice.auto_tts_mode).strip().lower() == "voice_only" else "all"
        return cls(home, Strings.for_profile(home.path, config, environ),
                   enabled if parse_bool(voice.auto_tts) else "off")

    @property
    def path(self) -> Path:
        return self.home.root / "gateway_voice_mode.json"

    def key(self, chat: ChatRef) -> str:
        base = f"{chat.platform}:{chat.chat_id}"
        return base if self.home.profile.is_default else f"{self.home.profile}:{base}"

    def mode(self, chat: ChatRef, *, explicit: bool = False) -> str:
        default = "off" if explicit else self.default
        modes = fs.read_json(self.path)
        if modes is fs.MISSING:
            return default
        if not isinstance(modes, dict):
            return "off"
        key = self.key(chat)
        if key in modes:
            return modes[key] if modes[key] in ("all", "voice_only") else "off"
        # A pre-platform entry can only veto the default. It cannot opt a different bot in.
        return "off" if self.home.profile.is_default and modes.get(chat.chat_id) == "off" else default

    def command(self, chat: ChatRef, arg: str, *, channels: VoiceChannels | None = None,
                info: VoiceInfo | None = None) -> str:
        """Set or toggle the chat's mode under the shared file lock. *channels*: the platform has voice
        channels (the help says how to join one); *info*: the one bound to this chat, for the status."""
        try:
            t = self.labels
            action = arg.strip().lower()
            if action == "status":
                label = t("gateway.voice.label_" + self.mode(chat, explicit=True))
                lines = [t("gateway.voice.status_mode", label=label)]
                if info is not None:   # `main`'s status lists the channel and who is in it
                    lines += [t("gateway.voice.status_channel", channel=info.name),
                              t("gateway.voice.status_participants", count=len(info.members))]
                    lines += [t("gateway.voice.status_member", name=name, status="") for name in info.members]
                return "\n".join(lines)
            if action in ("channel", "join", "leave"):
                return t("gateway.voice.channel_unsupported")
            key = self.key(chat)
            reply = ""

            def change(modes: JsonObject) -> None:
                nonlocal reply
                if not isinstance(modes, dict):
                    raise ValueError("Invalid gateway voice settings")
                if action in ("on", "enable"):
                    modes[key], reply = "voice_only", t("gateway.voice.enabled_voice_only")
                elif action in ("off", "disable"):
                    modes[key], reply = "off", t("gateway.voice.disabled_text")
                elif action == "tts":
                    modes[key], reply = "all", t("gateway.voice.tts_enabled")
                else:
                    enable = modes.get(key, "off") == "off"
                    modes[key] = "voice_only" if enable else "off"
                    toggle = t("gateway.voice.enabled_short" if enable else "gateway.voice.disabled_short")
                    help_channels = t("gateway.voice.help_channels" if isinstance(channels, HearsVoice)
                                      else "gateway.voice.help_channels_speaking") if channels is not None else ""
                    reply = t("gateway.voice.help", toggle=toggle, channels=help_channels)

            fs.update_json(self.path, change, default=dict, mode=0o600)
            return reply
        except (OSError, ValueError):
            return "Could not read or save voice preferences. Check gateway_voice_mode.json and try again."

    async def channel(self, adapter: VoiceChannels, chat: ChatRef, user: UserId | None, action: str) -> str:
        """`/voice channel` (or `join`) and `/voice leave` where the platform has voice channels (`main`'s
        `_handle_voice_channel_join` / `_leave`): joining binds the voice channel to this chat and turns its
        spoken replies on ("all"); leaving turns them off."""
        t = self.labels
        if action == "leave":
            if not await adapter.leave_voice(chat):   # the server's voice connection, from any of its channels
                return t("gateway.voice.channel_not_joined")
            await asyncio.to_thread(self.set, chat, "off")
            return t("gateway.voice.channel_left")
        match await adapter.join_voice(chat, user):
            case Joined(name=name):
                await asyncio.to_thread(self.set, chat, "all")
                listens = isinstance(adapter, HearsVoice)
                return t("gateway.voice.channel_joined" if listens else "gateway.voice.channel_joined_speaking",
                         name=name)
            case JoinFailed(error=error):
                return t("gateway.voice.channel_join_failed", error=error)
            case JoinRefusal.DEPS_MISSING:
                return t("gateway.voice.channel_deps_missing", hint=f"hermes pm install --extra {chat.platform}")
            case refusal:
                return t(f"gateway.voice.channel_{_REFUSALS[refusal]}")

    def set(self, chat: ChatRef, mode: str) -> None:
        """Store *chat*'s mode (a voice channel joined or left)."""
        def change(modes: JsonObject) -> None:
            if not isinstance(modes, dict):
                raise ValueError("Invalid gateway voice settings")
            modes[self.key(chat)] = mode

        try:
            fs.update_json(self.path, change, default=dict, mode=0o600)
        except (OSError, ValueError) as error:
            log.warning("voice: could not save the mode of %s: %s", chat.platform, type(error).__name__)

    async def deliver(self, speaker: Callable[[], HomeSpeech], lane: Lane, target: ReplyTarget, turn: str,
                      text: str, *, voice_input: bool) -> None:
        """The answer is already visible. Failure of its audio copy leaves that reply intact."""
        platform = target.chat.platform
        kind = MediaKind.VOICE if MediaKind.VOICE in lane.caps.files else MediaKind.AUDIO
        channel = lane.adapter if isinstance(lane.adapter, VoiceChannels) and lane.adapter.in_voice(target.chat) \
            else None
        if platform in ("a2a", "local") or (kind not in lane.caps.files and channel is None):
            return
        try:
            mode = await asyncio.to_thread(self.mode, target.chat)
            if mode != "all" and not (voice_input and mode == "voice_only"):
                return
            ctx = await asyncio.to_thread(speaker)
            with tempfile.TemporaryDirectory(dir=ctx.home.mkdir("cache", "voice")) as directory:
                render = asyncio.create_task(asyncio.to_thread(voice_files, text, ctx, platform, Path(directory)))
                try:
                    files = await asyncio.shield(render)
                except asyncio.CancelledError:
                    ctx.cancel.set()
                    await asyncio.gather(render, return_exceptions=True)
                    raise
                for index, path in enumerate(files):
                    if channel is not None and await channel.speak(target.chat, str(path)):
                        continue   # played in the voice channel bound to this chat (`main`'s `play_tts`)
                    out = Outbound(target, key=f"voice:{turn}:{index}", file=OutFile(str(path), kind))
                    result = await lane.write(lambda out=out: lane.adapter.send(out), target.chat)
                    if result.outcome is not Outcome.OK:
                        log.warning("%s: sending a voice reply failed", platform)
                        break
        except (SynthesisError, OSError, ValueError, Unreadable) as error:
            log.warning("%s: cannot produce voice reply (%s)", platform, type(error).__name__)


@dataclass(slots=True)
class TurnSpeech:
    """Associate audio with this turn's TTS call IDs. Other tools may quote arbitrary MEDIA: text."""

    voice_input: bool
    reply: str = ""
    calls: set[str] = field(default_factory=set)
    tags: list[str] = field(default_factory=list)
    sent: set[Path] = field(default_factory=set)

    def observe(self, message: Message) -> None:
        for part in message.parts:
            if message.role == "assistant" and part.kind == "tool_call":
                if tool_search.invoked_name(part.name, part.arguments) == "text_to_speech":
                    self.calls.add(part.call)
            elif (message.role == "tool" and part.kind == "tool_result" and part.call in self.calls
                  and not part.is_error and part.end in (None, "succeeded")):
                try:
                    result = parse_object(part.content)
                except NotJson:
                    # Older TTS tools returned the directive itself.
                    if part.content.lstrip().startswith(("MEDIA:", "[[audio_as_voice]]")):
                        self.tags.append(part.content)
                    continue
                tag = result.get("media_tag")
                if result.get("success") is True and isinstance(tag, str):
                    self.tags.append(tag)

    def attachments(self, home: Home, policy: Policy) -> list[media.Directive]:
        """Apply the same delivery policy as an explicit MEDIA: line and avoid a second copy."""
        found: list[media.Directive] = []
        seen = set(self.sent)
        for tag in self.tags:
            files, _ = media.directives(tag, home=home, policy=policy)
            for file in files:
                if file.kind in (MediaKind.AUDIO, MediaKind.VOICE) and file.path not in seen:
                    seen.add(file.path)
                    found.append(file)
        return found
