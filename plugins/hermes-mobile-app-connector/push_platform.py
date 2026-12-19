"""The send-only `push` platform (`deliver: push`), as main's PushAdapter (push/adapter.py): a message the gateway
delivers to it (a cron job's result, a message sent to its home) reaches every paired phone through the push relay.

It is on when the relay settings are in the environment or a phone paired through `/pair` (`paired`, main's
`env_enablement_fn`), with `device` as its home unless HERMES_MOBILE_PUSH_HOME_CHANNEL names another (any value
works: the relay fans out to every paired device). The relay settings are read again for every send, so a re-pair
or an unpair reaches a running gateway. One delivery is one push: the gateway hands the whole text over (`max_len`
never cuts it); the preview is shortened, and the full text is filed as a stored conversation the app opens
("Scheduled delivery" for a cron job's, "Push delivery" otherwise), as main files a delivery that names no run.
"""

import asyncio
import re
import urllib.error
from collections.abc import Sequence

from hermes_plugin import Plugin, PluginError
from hermes_plugin.platform import (
    AdapterCaps,
    ChatRef,
    Command,
    Fatal,
    Identity,
    MediaRef,
    Origin,
    Outbound,
    PlatformSetup,
    ReplyTarget,
    SendResult,
    Sink,
)

from . import pairing, push
from .profile import Profile

# One message is one notification and one stored conversation: the gateway must never split it.
CAPS = AdapterCaps(max_len=1_000_000, max_parts=1)
_CRON = re.compile(r'Cronjob Response: (?P<name>[^\n]*)\n\(job_id: [^\n)]+\)\n-{13}\n\n(?P<body>.*?)'
                   r'(?:\n\nTo stop or manage this job, send me a new message \(e\.g\. "stop reminder (?P=name)"\)\.)?',
                   re.DOTALL)
_DEVICE_RESULT = re.compile(r"hermes-mobile-device-access-[0-9a-f]{32}")
_SYSTEM = ("⚠️ gateway ", "gateway shutting down", "gateway restarting", "⚠️ hermes is shutting down",
           "⚠️ hermes is restarting", "♻️ gateway ", "♻ gateway ", "gateway online", "gateway restarted")


def paired(plugin: Plugin) -> bool:
    """The platform is on when a relay URL and install key are set or stored by a pairing."""
    relay_url, install_key = pairing.relay_settings(Profile(plugin), extra=pairing.configured_extra(Profile(plugin)))
    return bool(relay_url and install_key)


def make(setup: PlatformSetup) -> PushAdapter:
    return PushAdapter(Profile(setup.plugin), dict(setup.extra))


def payload(profile: Profile, text: str, chat_id: str, origin: Origin | None = None) -> dict:
    """The notification for one delivery (main's `_build_payload`): a cron job's header and footer are taken off and
    its name goes on the second line. A scheduled job's delivery names the job and, when it is the run's answer, the
    run's conversation (main's in-gateway route metadata: job_id, notify, session_id), which the app opens; any other
    delivery's full text is filed first as a conversation of its own."""
    cron = _CRON.fullmatch(text)
    body = cron["body"] if cron else text
    lowered = body.strip().lower()
    kind = "delivery" if cron or not lowered.startswith(_SYSTEM) else "system"
    notification: dict = {"title": "Hermes", "body": body[:push.MAX_MESSAGE_LENGTH], "kind": kind}
    if cron:
        notification["subtitle"] = "Device update" if _DEVICE_RESULT.fullmatch(cron["name"]) else cron["name"].strip()
    if chat_id:
        notification["thread_id"] = chat_id
    hermes: dict = {"profile": profile.name, "kind": kind}
    if origin is not None:
        # main's route metadata carries cron.delivery.notify too; its privacy filter drops it before the relay, so
        # the push is the same either way (this build reads that setting nowhere yet: gateway-platforms.md).
        hermes |= {"job_id": origin.job_id, "notify": True}
        if origin.session_id:
            hermes |= {"session_id": origin.session_id, "source": "cron"}
    if kind == "delivery" and "session_id" not in hermes:
        # main files the text as the notification shows it (a cron job's without its header), so a cron job's sent
        # without its run reads as a push delivery here unless the delivery names its job.
        source = "cron" if origin is not None or body.startswith("Cronjob Response:") else "push"
        try:
            session_id = profile.plugin.sessions.record(source, "", body)
        except PluginError as error:   # the notification still goes out; only its conversation is lost
            profile.plugin.log.warning("Could not save push delivery history: %s", error)
        else:
            hermes |= {"session_id": session_id, "source": source}
    notification["hermes"] = hermes
    return notification


class PushAdapter:
    caps = CAPS

    def __init__(self, profile: Profile, extra: dict) -> None:
        self.profile = profile
        self.extra = extra
        self._closed = asyncio.Event()

    def _relay(self) -> tuple[str, str]:
        return pairing.relay_settings(self.profile, extra=self.extra or pairing.configured_extra(self.profile))

    async def connect(self) -> Identity:
        resolved = pairing.resolve_relay_settings(self.profile, extra=self.extra or None)
        if resolved.url_refused:
            raise Fatal(f"push adapter not connected: {pairing.RELAY_URL_RULE} The install key travels with every "
                        "request.")
        if not resolved.relay_url or not resolved.install_key:
            raise Fatal("push adapter not configured: HERMES_MOBILE_PUSH_RELAY_URL and HERMES_MOBILE_PUSH_INSTALL_KEY "
                        "are required")
        return Identity("push", "Push")

    async def listen(self, sink: Sink) -> None:
        await self._closed.wait()   # nothing comes in from the phones on this platform

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        relay_url, install_key = self._relay()
        if not relay_url or not install_key:  # unpaired since connecting: nothing to send with
            self.profile.plugin.log.warning("push adapter not configured: no relay URL / install key; notification "
                                            "not sent")
            return SendResult.refused("push relay URL / install key not configured")
        notification = await asyncio.to_thread(payload, self.profile, out.text, str(out.target.chat.chat_id),
                                               out.origin)
        try:
            status, response = await asyncio.to_thread(push.post, relay_url, install_key, self.profile.path,
                                                       notification)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:200]
            self.profile.plugin.log.warning("push relay rejected notification: %s %s", error.code, detail)
            return SendResult.refused(f"HTTP {error.code}: {detail}")
        except (OSError, ValueError) as error:
            self.profile.plugin.log.warning("push relay unreachable: %s", error)
            return SendResult.refused(str(error))
        if problem := push.failure(status, response):
            self.profile.plugin.log.warning("push relay did not deliver the notification: %s", problem)
            return SendResult.refused(problem)
        return SendResult.ok(None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("a push shows no drafts")

    async def edit(self, message_id: str, out: Outbound) -> SendResult:
        return SendResult.refused("a push cannot be edited")

    async def delete(self, chat: ChatRef, message_id: str) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: str, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise ValueError("nothing is received on the push platform")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("a push is never resolved")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


__all__ = ["PushAdapter", "make", "paired", "payload"]
