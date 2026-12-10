"""The noise-stripped shadow of text that a control or ANSI split hides a token in, for the gateway's
stream hold-back (``gateway/stream_consumer_redact.py``). Masking itself is ``hermes_core.redact``'s."""

from hermes_core.redact import strip_shadow

_strip_shadow = strip_shadow
