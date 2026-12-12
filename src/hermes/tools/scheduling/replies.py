"""Which autonomous replies have no content to deliver or remember."""

import re

NO_RESPONSE = "(No response generated)"
_SILENT = frozenset({"[silent]", "silent", "no_reply", "no reply"})
_WRAPPING = re.compile(r"^[`*_~\s]+|[`*_~\s]+$")


def silent(text: str) -> bool:
    """The run meant to say nothing (CRON-11): the whole reply is a silence marker (`[SILENT]`,
    `SILENT`, `NO_REPLY`, `NO REPLY`, any case, code or emphasis around it), or a one-line reply
    opens with `[SILENT]` (`[SILENT] no changes`). A reply with more lines is a report and is
    delivered: `main` also hid a report whose first or last line was a marker (`ALERT: disk full`
    / `Silent`), the bug class's counterexample."""
    stripped = text.strip()
    if not stripped:
        return False
    if _WRAPPING.sub("", stripped).lower() in _SILENT:
        return True
    return len(stripped.splitlines()) == 1 and _WRAPPING.sub("", stripped).upper().startswith("[SILENT]")
