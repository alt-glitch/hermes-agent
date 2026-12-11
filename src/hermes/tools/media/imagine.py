"""xAI Imagine storage, shared by image and video generation: xAI keeps the generated file and hands back
a reusable public URL (on unless `<section>.xai.storage.enabled: false`), and the user is told once per
profile that it may bill for it.

`<section>` is `image_gen` or `video_gen`; each has its own settings and its own once-per-profile notice.
"""

import datetime
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import ToolContext

MAX_EXPIRY = 30 * 24 * 3600
SAFE_EXPIRY = 2 * 24 * 3600
_PERMANENT = ("", "default", "none", "null", "never", "permanent", "forever", "0")


@dataclass(frozen=True, slots=True)
class Storage:
    """`<section>.xai.storage`, parsed once."""

    section: str
    enabled: bool
    public_url: bool
    expires_after: int | None       # seconds; None keeps the file without an automatic expiry

    @classmethod
    def read(cls, config: Mapping[str, object], section: str) -> Storage:
        node: object = config.get(section)
        for key in ("xai", "storage"):
            node = node.get(key) if isinstance(node, Mapping) else None
        raw = node if isinstance(node, Mapping) else {}
        return cls(section, parse_bool(raw.get("enabled"), True), parse_bool(raw.get("public_url"), True),
                   _expiry(raw.get("expires_after")))

    def notice(self) -> str:
        """What the user is told the first time storage applies; "" when it is off."""
        if not self.enabled:
            return ""
        retention = "without an automatic expiry"
        if self.expires_after is not None:
            days = self.expires_after / 86400
            retention = f"for about {days:g} day{'s' if days != 1 else ''}"
        return (f"xAI Imagine storage is enabled so generated media gets a reusable public URL {retention}. xAI may "
                f"bill for stored files and public URL hosting. Disable this with `{self.section}.xai.storage.enabled: "
                "false` or set `expires_after` to change the retention.")

    def options(self, prefix: str, extension: str) -> JsonObject | None:
        """The request's `storage_options`, or None when storage is off."""
        if not self.enabled:
            return None
        stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d-%H%M%S")
        options: JsonObject = {"filename": f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}.{extension}",
                               "public_url": self.public_url}
        if self.expires_after is not None:
            options["expires_after"] = self.expires_after
        return options


def _expiry(value: object) -> int | None:
    """A storage TTL in seconds, or None for permanent storage (omitted on the wire)."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _PERMANENT:
            return None
        try:
            value = int(text)
        except ValueError:
            return SAFE_EXPIRY
    if not isinstance(value, int | float) or isinstance(value, bool):
        return SAFE_EXPIRY
    return None if int(value) <= 0 else min(int(value), MAX_EXPIRY)


def first_notice(ctx: ToolContext, storage: Storage) -> str | None:
    """The notice the first time storage applies in this profile, then None (a marker under `state/`)."""
    notice = storage.notice()
    if not notice:
        return None
    marker = ctx.home.path / "state" / f"{storage.section}_xai_storage_notice_seen"
    try:
        if marker.exists():
            return None
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(datetime.datetime.now(datetime.UTC).isoformat() + "\n", encoding="utf-8")
    except OSError:
        pass
    return notice
