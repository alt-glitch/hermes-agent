"""The platform hint, the active-profile line and the session block (start date, model,
provider, platform)."""

import json
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from hermes.agent.prompt import texts as texts
from hermes.agent.prompt.facts import Facts
from hermes.core import clock, scalars

# The session block's trailer labels: what a stored prompt says it was built for (`hermes.agent.prompt.stored`).
SESSION_ID, MODEL, PROVIDER, PLATFORM = "Session ID", "Model", "Provider", "Platform"


@cache
def _adapter_hints() -> dict[str, Any]:
    """The messaging platforms' hints (each adapter's own wording, as data)."""
    return json.loads((Path(__file__).parent / "platform_hints.json").read_text(encoding="utf-8"))


def _builtin_hint(facts: Facts, key: str) -> str:
    """A core surface's hint, else the platform adapter's, with a note for each tool it names that
    this session has (so it never recommends a tool cron or the profile disabled)."""
    if hint := texts.PLATFORM_HINTS.get(key, ""):
        return hint
    data = _adapter_hints()
    entry = data["plugins"].get(key) if key else None
    if entry is None:
        return ""
    notes = [note for tool, note in entry.get("tool_notes", {}).items() if tool in facts.names]
    hint = " ".join([entry["hint"].rstrip(), *notes]) if notes else entry["hint"]
    if key == "telegram" and _telegram_rich(facts):
        hint = hint.rstrip() + " " + data["telegram_rich_messages"]
    return hint


def _telegram_rich(facts: Facts) -> bool:
    """`platforms.telegram.extra.rich_messages` over `gateway.platforms.telegram.extra`, leaf by leaf."""
    config = facts.inputs.config
    merged: dict[str, Any] = {}
    for path in (("gateway", "platforms", "telegram", "extra"), ("platforms", "telegram", "extra")):
        extra = config.get(path)
        merged.update(extra if isinstance(extra, dict) else {})
    return bool(merged.get("rich_messages"))


def _hint_for(facts: Facts, key: str) -> str:
    """The built-in hint for platform *key* under its `platform_hints.<key>` entry: `replace`
    substitutes, `append` adds, a bare string appends. A malformed entry leaves the built-in
    hint, so bad config never breaks the prompt."""
    builtin = _builtin_hint(facts, key)
    overrides = facts.inputs.config.get("platform_hints")
    entry = overrides.get(key) if key and isinstance(overrides, dict) else None
    if isinstance(entry, str):
        substitute, extra = "", entry.strip()
    elif isinstance(entry, dict):
        substitute, extra = _stripped(entry.get("replace")), _stripped(entry.get("append"))
    else:
        return builtin
    base = substitute or builtin
    return f"{base}\n\n{extra}".strip() if extra else base


def _stripped(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def platform_hint(facts: Facts) -> str:
    """The surface's hint. The desktop's embedded TUI pane gets a clarifier; a cron job also learns
    its delivery channel's hint, since its reply lands there."""
    key = facts.inputs.platform.lower().strip()
    hint = _hint_for(facts, key)
    env = facts.inputs.environ
    if key == "tui" and hint and texts.TUI_EMBEDDED_PANE not in hint \
            and scalars.parse_bool(env.get("HERMES_DESKTOP_TERMINAL"), False):
        hint += texts.TUI_EMBEDDED_PANE
    if key == "cron":
        deliver = (env.get("HERMES_CRON_AUTO_DELIVER_PLATFORM") or "").lower().strip()
        delivery = _hint_for(facts, deliver) if deliver and deliver != "cron" else ""
        if delivery:
            hint = f"{hint}\n\nDelivery destination ({deliver}): {delivery}".strip()
    return hint


def profile_line(facts: Facts) -> str:
    """Names the running profile so the agent does not confuse its skills/ with another's."""
    home = facts.inputs.home
    root = home.root
    if home.profile.is_default:
        return ("Active Hermes profile: default. Other profiles (if any) live "
                f"under {root}/profiles/<name>/. Each profile has its own "
                "skills/, plugins/, cron/, and memories/ that affect a different "
                "session than this one. Do not modify another profile's "
                "skills/plugins/cron/memories unless the user explicitly directs "
                "you to.")
    return (f"Active Hermes profile: {home.profile.name}. This session reads "
            f"and writes {home.path}/. The default "
            f"profile's data lives at {root}/skills/, {root}/plugins/, "
            f"{root}/cron/, {root}/memories/ — those belong to a "
            f"different session run from a different shell. Do NOT modify "
            f"another profile's skills/plugins/cron/memories unless the user "
            f"explicitly directs you to.")


def _zone_bits(now: datetime, facts: Facts) -> list[str]:
    """IANA name (only when configured), abbreviation and UTC offset: constant for the day."""
    abbrev, offset = clock.safe_strftime(now, "%Z"), clock.safe_strftime(now, "%z")
    bits = [facts.zone_name] if facts.zone_name else []
    if abbrev and abbrev != facts.zone_name:
        bits.append(abbrev)
    if offset:
        bits.append(f"UTC{offset[:3]}:{offset[3:]}")
    return bits


def session_block(facts: Facts, *, timeless: bool = False) -> str:
    """Date only, so the prompt is byte-stable for the day. A rebuild on a later day (compression)
    adds an "as of" line: the cache prefix is already being invalidated there. A *timeless* prompt (a Bot Chat,
    which lasts months) names only the time zone: a start date pinned that long is misinformation."""
    now, start = facts.now.at(facts.zone), facts.started.at(facts.zone)
    bits = _zone_bits(now, facts)
    suffix = f" ({', '.join(bits)})" if bits else ""
    text = f"Conversation started: {clock.safe_strftime(start, '%A, %B %d, %Y')}{suffix}"
    if timeless:
        text = f"Timezone: {', '.join(bits)}" if bits else ""
    elif now.strftime("%Y%m%d") != start.strftime("%Y%m%d"):
        text += (f"\nToday's date (as of the last context rebuild): {clock.safe_strftime(now, '%A, %B %d, %Y')} "
                 "— trust this over the start date for what day it is now; query tools for exact time.")
    i = facts.inputs
    trailer = ((SESSION_ID, i.session_id if facts.pass_session_id else None), (MODEL, i.model),
               (PROVIDER, i.provider), (PLATFORM, i.platform))
    return text + "".join(f"\n{label}: {value}" for label, value in trailer if value)
