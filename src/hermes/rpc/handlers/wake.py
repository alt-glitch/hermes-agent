"""One wake listener per connection. A match atomically relinquishes the claim."""

import base64
import binascii
import secrets
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from hermes.rpc import voice_types as vt
from hermes.rpc.server import Call, Fail

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.tools.media.wake import Listener, Plan


@dataclass(frozen=True, slots=True)
class Claim:
    status: vt.WakeStatus
    listener: Listener

    def close(self) -> None:
        self.listener.close()


def _status(plan: Plan) -> vt.WakeStatus:
    return vt.WakeStatus(enabled=plan.enabled, provider=plan.provider, phrase=plan.phrase, capture=plan.capture,
                         start_new_session=plan.config.start_new_session)


def control(call: Call[Services], params: vt.WakeControl) -> vt.WakeStatus:
    from hermes.rpc.handlers.capabilities import _speech
    from hermes.tools.media.wake import Busy, Listener, Plan, WakeError

    connection = call.connection
    if params.action in {"status", "start"}:
        speech = _speech(call.services.home)
        plan = Plan.of(speech)
        status = _status(plan)
        if params.action == "status":
            active = connection.wake
            return active.status if active else status
        if not plan.enabled:
            raise Fail("unsupported", "Enable wake words for the desktop in Settings.")
        try:
            listener = Listener(speech, plan)
        except Busy as error:
            raise Fail("busy", str(error)) from None
        except WakeError as error:
            raise Fail("unsupported", str(error)) from None
        status = replace(status, token=secrets.token_urlsafe(), frame_length=listener.frame_length)
        with connection.wake_lock:
            if connection.closed:
                listener.close()
                raise Fail("conflict", "Voice connection closed")
            connection.wake = Claim(status, listener)
            return status
    with connection.wake_lock:
        claim = connection.wake
        if claim is None or claim.status.token != params.token:
            raise Fail("conflict", "This wake word listener is no longer active.")
        status = claim.status
        if params.action == "feed":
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
            if not profile:
                return status
            status = replace(status, detected=True, profile=profile)
        connection.wake = None
        claim.close()
        return replace(status, token="", frame_length=0)
