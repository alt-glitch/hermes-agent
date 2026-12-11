"""What crosses the API boundary from a client or to it: a client's session id parsed once, a turn's error masked.

The one parser of a session id a client of the API names (a header, a request body) follows `main`'s rule.

`main` refuses, before anything is read or written under it, an id that could leave the sessions directory once
it is a file name, and one over 256 characters (its security fix ea1372d2af, the API boundary of #13437). Every
route of the API that takes a session id from a client goes through `client_session_id`; nothing else names one.
"""

import re

from hermes.core import ids
from hermes.core.ids import SessionId
from hermes.core.redact import Mode, Redactor

_CONTROL = re.compile(r"[\r\n\x00]")


class BadSessionId(ValueError):
    """A client's session id that cannot name a session; the text is `main`'s answer."""


def unsafe(text: str) -> bool:
    """Text with a control line break or NUL, or that could leave the sessions directory as a file name
    (`main`'s `_is_path_unsafe`, strict)."""
    drive = len(text) >= 2 and text[0].isalpha() and text[1] == ":"
    return bool(_CONTROL.search(text)) or ".." in text or "/" in text or "\\" in text or drive


def client_session_id(raw: str) -> SessionId:
    """The session *raw* names, stripped; raises `BadSessionId` with `main`'s message."""
    text = raw.strip()
    if not text or unsafe(text):
        raise BadSessionId("Invalid session ID")
    if len(text) > ids.MAX_ID_CHARS:
        raise BadSessionId("Session ID too long")
    return ids.stored_session_id(text)


def agent_error(text: str | None) -> str | None:
    """A turn's error text as the API may show it: secrets masked, whatever the profile's redaction setting (`main`
    passes every agent error through `_redact_api_error_text` before the HTTP boundary, dbbd1d0f48)."""
    if not text:
        return text
    return str(Redactor().redact(text, Mode(force=True, egress=True)))
