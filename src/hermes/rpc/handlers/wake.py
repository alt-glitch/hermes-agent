"""One wake listener per connection. A match atomically relinquishes the claim."""

import base64
import binascii
import secrets
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.rpc import voice_types as vt
from hermes.rpc.handlers import voice
from hermes.rpc.server import Call, Fail
from hermes.tools.media.wake import Busy, Listener, Plan, WakeError

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


@dataclass(frozen=True, slots=True)
class Claim:
    status: vt.WakeStatus
    listener: Listener

    def close(self) -> None:
        self.listener.close()


def _status(plan: Plan) -> vt.WakeStatus:
    return vt.WakeStatus(enabled=plan.enabled, provider=plan.provider, phrase=plan.phrase, capture=plan.capture,
                         start_new_session=plan.config.start_new_session)


def _check(call: Call[Services]) -> None:
    """Under the wake lock. Revocation also stops a locally running microphone."""
    try:
        voice.check_owner(call)
    except Fail:
        listener, call.connection.wake = call.connection.wake, None
        if listener is not None:
            listener.close()
        raise


def _persist(call: Call[Services], enabled: bool) -> bool:
    """`wake_word.enabled` saved as the terminal's `/wake on|off` asked; False when config.yaml could not be written."""
    try:
        ConfigStore(call.services.home.path).set(("wake_word", "enabled"), enabled)
    except (OSError, ValueError, Unreadable):
        return False
    return True


def control(call: Call[Services], params: vt.WakeControl) -> vt.WakeStatus:
    connection = call.connection
    # The terminal UI listens on this machine's microphone for the terminal surfaces (`wake_word.surface` cli/tui);
    # the desktop for its own (gui).
    terminal = connection.client == "tui"
    if params.action in {"status", "start"}:
        with connection.wake_lock:
            _check(call)
        speech = voice.context(call.services.home)
        plan = Plan.of(speech, terminal=terminal)
        if terminal and params.persist:
            plan = replace(plan, enabled=True)   # an explicit /wake on arms whatever the profile says
        status = _status(plan)
        with connection.wake_lock:
            _check(call)
            active = connection.wake
            if params.action == "status":
                return active.status if active else status
            if active is not None and terminal:   # one listener per terminal: arming again is a no-op
                return active.status
        if not plan.enabled:
            raise Fail("unsupported", "Wake words are off for the terminal: /wake on arms them." if terminal
                       else "Enable wake words for the desktop in Settings.")
        try:
            listener = Listener(speech, plan)
        except Busy as error:
            raise Fail("busy", str(error)) from None
        except WakeError as error:
            raise Fail("unsupported", str(error)) from None
        status = replace(status, token=secrets.token_urlsafe(), frame_length=listener.frame_length)
        with connection.wake_lock:
            try:
                voice.check_owner(call)
            except Fail:
                listener.close()
                raise
            connection.wake = Claim(status, listener)
        # saved only once it listens (the classic prompt: a /wake on that fails to start never saves)
        return replace(status, persisted=_persist(call, True)) if terminal and params.persist else status
    if params.action == "stop" and terminal and params.persist:
        with connection.wake_lock:
            claim, connection.wake = connection.wake, None
        if claim is not None:
            claim.close()
        return replace(_status(Plan.of(voice.context(call.services.home), terminal=True)),
                       stopped=claim is not None, persisted=_persist(call, False))
    with connection.wake_lock:
        claim = connection.wake
        if claim is None or claim.status.token != params.token:
            raise Fail("conflict", "This wake word listener is no longer active.")
        status = claim.status
        if params.action == "feed":
            _check(call)
            try:
                if status.capture == "client":
                    if len(params.pcm) > 4 * status.frame_length:
                        raise ValueError
                    profile = claim.listener.feed(base64.b64decode(params.pcm, validate=True))
                elif params.pcm:
                    raise ValueError
                else:
                    profile = claim.listener.poll()
            except (binascii.Error, ValueError):
                raise Fail("invalid_params", "Expected one frame of mono 16 kHz PCM.", path="$.pcm") from None
            except Exception:
                connection.wake = None
                claim.close()
                raise Fail("internal", "Wake word detection stopped. Check the microphone and model.") from None
            _check(call)
            if not profile:
                return status
            status = replace(status, detected=True, profile=profile)
        connection.wake = None
        claim.close()
        return replace(status, token="", frame_length=0)
