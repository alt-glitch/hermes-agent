"""The platform hint, the active-profile line and the session block (start date, model,
provider, platform). Old source: `agent/system_prompt.py:56-84,392-545`."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from hermes_agent.agent.prompt import texts
from hermes_agent.agent.prompt.facts import Facts
from hermes_core import clock, scalars


def _override(spec: Any, default_hint: str) -> str:
    """`platform_hints.<platform>`: `replace` substitutes, `append` adds (a bare string means
    append); a malformed entry leaves the default, so bad config never breaks the prompt."""
    if isinstance(spec, str):
        spec = {"append": spec}
    if not isinstance(spec, dict):
        return default_hint
    replace_text, append_text = (v.strip() if isinstance(v, str) else "" for v in (spec.get("replace"), spec.get("append")))
    base = replace_text or default_hint
    return f"{base}\n\n{append_text}".strip() if append_text else base


def _hint_for(facts: Facts, key: str) -> str:
    overrides = facts.inputs.config.get("platform_hints")
    spec = overrides.get(key) if key and isinstance(overrides, dict) else None
    return _override(spec, texts.PLATFORM_HINTS.get(key, ""))


def platform_hint(facts: Facts) -> str:
    """Core surfaces only: a messaging platform's hint ships with its adapter (not ported yet).
    The desktop's embedded TUI pane gets a clarifier; a cron job also learns its delivery
    channel's hint, since its reply lands there."""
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


def session_block(facts: Facts) -> str:
    """Date only, so the prompt is byte-stable for the day. A rebuild on a later day (compression)
    adds an "as of" line: the cache prefix is already being invalidated there."""
    now, start = facts.now.at(facts.zone), facts.started.at(facts.zone)
    bits = _zone_bits(now, facts)
    suffix = f" ({', '.join(bits)})" if bits else ""
    text = f"Conversation started: {clock.safe_strftime(start, '%A, %B %d, %Y')}{suffix}"
    if now.strftime("%Y%m%d") != start.strftime("%Y%m%d"):
        text += (f"\nToday's date (as of the last context rebuild): {clock.safe_strftime(now, '%A, %B %d, %Y')} "
                 "— trust this over the start date for what day it is now; query tools for exact time.")
    i = facts.inputs
    trailer = (("Session ID", i.session_id if facts.pass_session_id else None), ("Model", i.model),
               ("Provider", i.provider), ("Platform", i.platform))
    return text + "".join(f"\n{label}: {value}" for label, value in trailer if value)
