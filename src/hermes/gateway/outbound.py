"""One message to a configured platform, sent without a running gateway: `main`'s outbound path
(`gateway/outbound/send.py`, `targets.py`), which `hermes send` and scripts use.

A target is `platform`, `platform:chat` or `platform:chat:thread`. Without a chat the platform's home channel is
used. A chat is taken as written when it has the platform's own id shape, read as `main` reads it: a number
(negative for Telegram groups) with an optional Telegram topic, an E.164 number on the phone platforms, a Matrix
`!room` or `@user`, an XMPP JID, a Telegram `@username`, an e-mail address, a WhatsApp JID, a Signal `group:`, an
ntfy topic. A channel name (`discord:#ops`) needs the channel directory, which this version does not keep: it is
refused with `main`'s words for a name the directory does not hold.

The platform's adapter is built from the profile's settings exactly as the gateway builds it, opened for sending
only (`SendsAlone`: no polling, no webhook change, so a running gateway is not disturbed), and the text goes
through the gateway's own write path (rendering, splitting at the platform's limit, retry-after), then each
`MEDIA:` file. `[[as_document]]` sends every file as a document."""

import contextlib
import logging
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from hermes.core.config.env import EnvFile
from hermes.core.home import Home
from hermes.gateway import platforms
from hermes.gateway.adapter import Fatal, PlatformSpec, SendsAlone
from hermes.gateway.config import GatewaySettings, PlatformSettings, platform_settings
from hermes.gateway.delivery import files
from hermes.gateway.delivery.writes import Lane, Reply
from hermes.gateway.inbound import media
from hermes.gateway.process.serve import load_config, profile_environ
from hermes.gateway.types import ChatRef, ChatType, MediaKind, Outcome, ReplyTarget, ids
from hermes.plugins import Plugins, has_any, platform_specs

log = logging.getLogger("hermes.gateway.outbound")

# `main`'s targets.py and the official platforms' `target_ref_syntax_fn`
_PHONE_PLATFORMS = frozenset({"photon", "signal", "sms", "whatsapp"})
_E164 = re.compile(r"^\s*\+(\d{7,15})\s*$")
_TELEGRAM = re.compile(r"^\s*(-?\d+)(?::(\d+))?\s*$")
_TELEGRAM_USERNAME = re.compile(r"@[A-Za-z0-9_]{4,32}")
_EMAIL = re.compile(r"^\s*[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\s*$")
_WHATSAPP_JID = re.compile(r"^\s*[\w-]+@(?:g\.us|s\.whatsapp\.net|lid|broadcast|newsletter)\s*$", re.IGNORECASE)
_PHOTON_DM = re.compile(r"^any;-;\+\d{6,}$")
_HOME_ENV_OVERRIDES = {"email": "EMAIL_HOME_ADDRESS"}


@dataclass(frozen=True, slots=True)
class Delivered:
    """It was sent. *home*: to the platform's home channel (no chat was named)."""

    platform: str
    chat_id: str
    thread_id: str | None
    message_id: str | None
    home: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def note(self) -> str | None:
        """`main`'s note on a send to the home channel."""
        return f"Sent to {self.platform} home channel (chat_id: {self.chat_id})" if self.home else None


@dataclass(frozen=True, slots=True)
class Refused:
    """Nothing (or not everything) was sent, and why, in `main`'s words. *delivery*, for a send the platform did not
    take (`main`'s `DeliveryOutcome`): `none` (refused: safe to retry), `uncertain` (it may have landed unseen) or
    `partial` (*delivered* names the messages that landed); None when nothing was tried."""

    error: str
    delivery: Literal["none", "uncertain", "partial"] | None = None
    delivered: tuple[str, ...] = ()

    @property
    def retryable(self) -> bool:
        return self.delivery == "none"


class _Unresolved(Exception):
    pass


def explicit(platform: str, ref: str) -> tuple[str, str | None] | None:
    """(chat, thread) when *ref* has *platform*'s own id shape (`main`'s `_parse_target_ref` with the official
    platforms' target syntax first); None when it would need the channel directory. A Signal `group:` with no id
    is no target at all (`_Unresolved`)."""
    match platform:
        case "telegram":
            if found := _TELEGRAM.fullmatch(ref):
                return found.group(1), found.group(2)
            value = ref.strip()
            if _TELEGRAM_USERNAME.fullmatch(value):
                return value, None
        case "email" if _EMAIL.fullmatch(ref):
            return ref.strip(), None
        case "whatsapp" if _WHATSAPP_JID.fullmatch(ref):
            return ref.strip(), None
        case "photon" if _PHOTON_DM.fullmatch(ref):
            return ref.strip(), None
        case "ntfy" if ref.strip():
            return ref.strip(), None
        case "signal" if ref.strip().startswith("group:"):
            group = ref.strip()[len("group:"):].strip()
            if not group:
                raise _Unresolved
            return f"group:{group}", None
    if platform in _PHONE_PLATFORMS and _E164.fullmatch(ref):
        return ref.strip(), None
    if (ref.lstrip("-").isdigit() or (platform == "matrix" and ref.startswith(("!", "@")))
            or (platform == "xmpp" and "@" in ref)):
        return ref, None
    return None


async def send(home: Home, environ: Mapping[str, str], target: str, message: str) -> Delivered | Refused:
    """Send *message* to *target* (`platform[:chat[:thread]]`) with the profile's credentials, as `main`'s
    `send_message_tool` does for `hermes send`."""
    if not target or not message:
        return Refused("Both 'target' and 'message' are required")
    name, _, ref = target.partition(":")
    name, ref = name.strip().lower(), ref.strip()
    spec = _spec(home, environ, name)
    if isinstance(spec, Refused):
        return spec
    chat: tuple[str, str | None] | None = None
    if ref:
        try:
            chat = explicit(name, ref)
        except _Unresolved:
            chat = None
        if chat is None:
            return Refused(f"Could not resolve '{ref}' on {name}. Run `hermes send --list` to see available targets.")
    own = profile_environ(home, environ)
    tree, user = load_config(home, own, quiet=True)
    configured = platform_settings(tree, user, own, spec.name, spec.env, spec.env_prefix, home_env=spec.home_env,
                                   home_default=spec.home_default, requires=spec.requires,
                                   switched_on=spec.switched_on, home=spec.home)
    if configured is None:
        return Refused(_not_configured(home, own, spec, user))
    used_home = chat is None
    if chat is None:
        if configured.home_channel is None:
            home_env = _HOME_ENV_OVERRIDES.get(name, spec.home_env or f"{spec.env_prefix}_HOME_CHANNEL")
            return Refused(f"No home channel set for {name} to determine where to send the message. Either specify "
                           f"a channel directly with '{name}:CHANNEL_NAME', or set a home channel via: hermes config "
                           f"set {home_env} <channel_id>")
        chat = (str(configured.home_channel.chat_id),
                str(configured.home_channel.thread_id) if configured.home_channel.thread_id is not None else None)
    settings = GatewaySettings.parse(tree, own)
    found, text = media.directives(message, home=home, policy=settings.media)
    return await _deliver(home, spec, configured, chat, text, found, used_home, silent=_silent(name, tree, own))


def _silent(name: str, tree: Mapping[str, object], environ: Mapping[str, str]) -> bool:
    """`main`'s Telegram push mode for a send nobody asked to ring: `HERMES_TELEGRAM_NOTIFICATIONS`, else
    `display.platforms.telegram.notifications`; `important` (the default, and any unknown value) sends it silently,
    `all` rings (`telegram_outbound.resolve_notifications_mode`, `notification_kwargs`)."""
    if name != "telegram":
        return False
    mode = environ.get("HERMES_TELEGRAM_NOTIFICATIONS", "").strip().lower()
    if not mode:
        display = tree.get("display")
        per = display.get("platforms") if isinstance(display, Mapping) else None
        own = per.get("telegram") if isinstance(per, Mapping) else None
        raw = own.get("notifications") if isinstance(own, Mapping) else None
        mode = "" if raw is None else str(raw).strip().lower()
    return mode != "all"


def _spec(home: Home, environ: Mapping[str, str], name: str) -> PlatformSpec | Refused:
    if (spec := platforms.BY_NAME.get(name)) is not None:
        return spec
    for slot in platforms.LEFT_OUT:
        if slot.name == name:
            return Refused(slot.notice())
    if has_any(home):
        with contextlib.closing(Plugins.open(home, environ)) as plugins:
            specs, _clashes = platform_specs(plugins, frozenset(platforms.BY_NAME))
            for spec in specs:
                if spec.name == name:
                    return spec
    return Refused(f"Unknown or unregistered plugin platform: {name}")


def _not_configured(home: Home, environ: Mapping[str, str], spec: PlatformSpec, user: Mapping[str, object]) -> str:
    """`main`'s `_not_configured_error`: where it looked and what each place held, names only."""
    names = "/".join(spec.env) or "credentials"
    env_path, config_path = home.path / ".env", home.path / "config.yaml"
    if env_path.exists():
        try:
            keys = set(EnvFile.parse(env_path.read_bytes()).resolve({}))
        except (OSError, ValueError):
            keys = set()
        dotenv = f"{names} present" if keys & set(spec.env) else f"no {names}"
    else:
        dotenv = "missing"
    block = user.get("platforms")
    block = block.get(spec.name) if isinstance(block, Mapping) else None
    if not config_path.exists():
        config = "missing"
    elif not isinstance(block, Mapping):
        config = f"no platforms.{spec.name} block"
    elif block.get("enabled") is False:
        config = f"platforms.{spec.name}.enabled: false"
    else:
        config = f"platforms.{spec.name} has no token"
    present = f"{names} set" if any(environ.get(variable) for variable in spec.env) else f"{names} unset"
    return (f"Platform '{spec.name}' is not configured. Looked in: {env_path} ({dotenv}), {config_path} ({config}), "
            f"environment ({present}), external secret sources ({_secret_sources(user)}).")


def _secret_sources(user: Mapping[str, object]) -> str:
    section = user.get("secrets")
    if not isinstance(section, Mapping):
        return "none configured"
    states = [f"{name}: {'enabled' if value.get('enabled', True) is not False else 'disabled'}"
              for name, value in section.items() if isinstance(value, Mapping)]
    return ", ".join(states) or "none configured"


_CAPTIONABLE = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".avi", ".mkv", ".webm",
                          ".3gp", ".pdf", ".doc", ".docx", ".txt", ".md", ".csv", ".xlsx", ".zip"})
_CAPTION_CHARS = {"telegram": 1024}   # Telegram's caption limit; elsewhere the platform's message limit


def _caption(text: str, found: list[media.Directive], platform: str, lane: Lane) -> str | None:
    """The words as the caption of the one file they come with, when that file takes one and they fit; None when
    they go as their own message (more than one file, a voice or audio note, too long, no words)."""
    words = text.strip()
    if (not words or len(found) != 1 or found[0].kind in (MediaKind.VOICE, MediaKind.AUDIO)
            or found[0].path.suffix.lower() not in _CAPTIONABLE
            or len(words) > _CAPTION_CHARS.get(platform, lane.caps.max_len)):
        return None
    return words


def _refused(spec: PlatformSpec, reply: Reply) -> Refused:
    """The words did not all go: the platform's reason, as `main`'s standalone senders word it, and what landed."""
    landed = tuple(str(part.message_id) for part in reply.parts if part.outcome is Outcome.OK and part.message_id)
    unknown = any(part.outcome is Outcome.UNKNOWN for part in reply.parts)
    delivery = "partial" if landed else "uncertain" if unknown else "none"
    return Refused(f"{spec.label} send failed: {reply.error or 'the platform did not confirm the message'}"[:900],
                   delivery, landed)


async def _deliver(home: Home, spec: PlatformSpec, configured: PlatformSettings, chat: tuple[str, str | None],
                   text: str, found: list[media.Directive], used_home: bool, *, silent: bool) -> Delivered | Refused:
    try:
        adapter = spec.load()(configured, home)
    except Fatal as fatal:
        return Refused(str(fatal))
    if not isinstance(adapter, SendsAlone):
        return Refused(f"No live adapter for platform '{spec.name}'. Is the gateway running with this platform "
                       "connected? This version sends to it only from the running gateway.")
    try:
        await adapter.open_to_send()
    except Fatal as fatal:
        return Refused(str(fatal))
    except (ConnectionError, OSError, TimeoutError) as error:
        return Refused(f"Send failed: {error}")
    try:
        lane = Lane(adapter)
        chat_id, thread_id = chat
        target = ReplyTarget(ChatRef(spec.name, ids.chat_id(chat_id), ChatType.DM,
                                     thread_id=ids.thread_id(thread_id) if thread_id is not None else None))
        message_id: str | None = None
        caption = _caption(text, found, spec.name, lane)
        if caption is not None:   # the words ride on the one file (`main`'s `_media_caption_split`)
            text = ""
        if text.strip():
            reply = Reply(lane, target, key=f"send:{time.monotonic_ns()}", silent=silent)
            if not await reply.show(text, final=True):
                return _refused(spec, reply)
            message_id = next((str(part.message_id) for part in reversed(reply.parts) if part.message_id), None)
        elif not found:
            return Refused("No deliverable text or media remained after processing MEDIA tags")
        for index, directive in enumerate(found):
            if (why := await files.attach(lane, target, directive, caption, tell=False, silent=silent)) is not None:
                return Refused(f"Adapter media send failed after {index}/{len(found)} files: {why}"[:900])
        return Delivered(spec.name, chat_id, thread_id, message_id, home=used_home)
    finally:
        await adapter.close()
