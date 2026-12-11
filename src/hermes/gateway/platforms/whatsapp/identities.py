"""WhatsApp identities: one person under two ids, folded to the one `main` keyed sessions by.

WhatsApp names an account by its phone JID (`15551234567@s.whatsapp.net`) or by a LID (`999…@lid`),
and a device by `<user>:<device>@<domain>`. The bridge records which phone owns which LID in its
session dir: `lid-mapping-<phone>.json` holds the phone's LID and `lid-mapping-<lid>_reverse.json`
the LID's phone. Pairing, allowlists and session keys use the bare number; the session key uses the
shortest number reachable through those files, so a person keeps one conversation whichever id a
message carries (`main`'s `gateway/whatsapp_identity.py`).
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

_SAFE = re.compile(r"[A-Za-z0-9@.+\-]+")
_PHONE = re.compile(r"\+?[\d\s().\-]+")
_DEVICE = re.compile(r":\d+(?=@)")
_NOT_DIGIT = re.compile(r"\D+")


def bare(value: object) -> str:
    """The number alone: the first `+`, a `:device` and the `@domain` dropped (`"+6012:4@lid"` -> `"6012"`)."""
    return str(value or "").strip().replace("+", "", 1).split(":", 1)[0].split("@", 1)[0]


def device_free(value: object) -> str:
    """A JID without its device part (`"6012:4@lid"` -> `"6012@lid"`), for comparing the bot's ids."""
    return _DEVICE.sub("", str(value or "").strip())


def jid(value: str) -> str:
    """An address the bridge can send to: a bare phone becomes `<digits>@s.whatsapp.net`, a device JID
    loses its device; anything else is passed on for the bridge to refuse."""
    text = value.strip()
    if "@" in text:
        user, _, domain = text.partition("@")
        return f"{user.split(':', 1)[0]}@{domain}"
    if _PHONE.fullmatch(text) and (digits := _NOT_DIGIT.sub("", text)):
        return f"{digits}@s.whatsapp.net"
    return text


def is_broadcast(chat_id: str) -> bool:
    """Status updates and channel posts: never answered (a reply to a Story spams the status feed)."""
    lowered = chat_id.strip().lower()
    return lowered.endswith(("@broadcast", "@newsletter"))


def _mapped(path: Path) -> str:
    try:
        return bare(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError):
        return ""


def aliases(identifier: str, session: Path) -> set[str]:
    """Every number reachable from *identifier* through the mapping files, itself included."""
    start = bare(identifier)
    found: set[str] = set()
    queue = [start] if start else []
    while queue:
        current = queue.pop(0)
        if current in found or not _SAFE.fullmatch(current):
            continue
        found.add(current)
        for suffix in ("", "_reverse"):
            mapped = _mapped(session / f"lid-mapping-{current}{suffix}.json")
            if mapped and mapped not in found:
                queue.append(mapped)
    return found


def canonical(identifier: str, session: Path) -> str:
    """The number a session key uses: the shortest alias (ties: the smallest), `""` for no id."""
    found = aliases(identifier, session)
    return min(found, key=lambda alias: (len(alias), alias)) if found else ""


def is_lid(number: str, identifier: str, session: Path) -> bool:
    """Whether *number* (a canonical number of *identifier*) is a LID: only a LID has a reverse mapping
    file, and with none the id it came from says."""
    if (session / f"lid-mapping-{number}_reverse.json").exists():
        return True
    return number == bare(identifier) and identifier.strip().lower().endswith("@lid")


def allowed(candidate: str, entries: Iterable[str], session: Path) -> bool:
    """Whether *candidate* is on an allowlist written in any of its forms (phone, LID, JID, `+`)."""
    listed = set(entries)
    if not listed:
        return False
    if candidate in listed:
        return True
    mine = aliases(candidate, session)
    return bool(mine) and any(entry == "*" or bare(entry) in mine or aliases(entry, session) & mine
                              for entry in listed)
