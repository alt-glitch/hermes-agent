"""What a one-off send (`hermes.gateway.outbound`) needs to know about a platform, as functions the platform's
`PlatformSpec` points at: the platform's own target syntax (`main`'s `target_ref_syntax_fn`) and its push mode.
Pure: no adapter module is imported."""

import enum
import re
from collections.abc import Mapping

type Chat = tuple[str, str | None]
"""(chat id, thread id) as the platform's adapter takes them."""


class Unclaimed(enum.Enum):
    """The platform's syntax says *ref* is no id of its own: it is a name (`main`'s `NOT_EXPLICIT`); the generic
    id shapes are not tried."""

    NAME = enum.auto()


_TELEGRAM = re.compile(r"^\s*(-?\d+)(?::(\d+))?\s*$")
_TELEGRAM_USERNAME = re.compile(r"@[A-Za-z0-9_]{4,32}")
_EMAIL = re.compile(r"^\s*[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\s*$")
_WHATSAPP_JID = re.compile(r"^\s*[\w-]+@(?:g\.us|s\.whatsapp\.net|lid|broadcast|newsletter)\s*$", re.IGNORECASE)
_PHOTON_DM = re.compile(r"^any;-;\+\d{6,}$")


def telegram(ref: str) -> Chat | Unclaimed | None:
    """`<chat id>[:<topic id>]` or an `@username` (`telegram_ids.parse_send_target`)."""
    if found := _TELEGRAM.fullmatch(ref):
        return found.group(1), found.group(2)
    value = ref.strip()
    return (value, None) if _TELEGRAM_USERNAME.fullmatch(value) else None


def email(ref: str) -> Chat | Unclaimed | None:
    return (ref.strip(), None) if _EMAIL.fullmatch(ref) else None


def whatsapp(ref: str) -> Chat | Unclaimed | None:
    return (ref.strip(), None) if _WHATSAPP_JID.fullmatch(ref) else None


def photon(ref: str) -> Chat | Unclaimed | None:
    return (ref.strip(), None) if _PHOTON_DM.fullmatch(ref) else None


def ntfy(ref: str) -> Chat | Unclaimed | None:
    """Any topic."""
    return (ref.strip(), None) if ref.strip() else None


def signal(ref: str) -> Chat | Unclaimed | None:
    """`group:<id>`; `group:` with no id is a name, not a group."""
    value = ref.strip()
    if not value.startswith("group:"):
        return None
    group = value[len("group:"):].strip()
    return (f"group:{group}", None) if group else Unclaimed.NAME


def telegram_quiet(tree: Mapping[str, object], environ: Mapping[str, str]) -> bool:
    """`main`'s Telegram push mode for a send nobody asked to ring: `HERMES_TELEGRAM_NOTIFICATIONS`, else
    `display.platforms.telegram.notifications`; `important` (the default, and any unknown value) sends it
    silently, `all` rings (`telegram_outbound.resolve_notifications_mode`, `notification_kwargs`)."""
    mode = environ.get("HERMES_TELEGRAM_NOTIFICATIONS", "").strip().lower()
    if not mode:
        display = tree.get("display")
        per = display.get("platforms") if isinstance(display, Mapping) else None
        own = per.get("telegram") if isinstance(per, Mapping) else None
        raw = own.get("notifications") if isinstance(own, Mapping) else None
        mode = "" if raw is None else str(raw).strip().lower()
    return mode != "all"
