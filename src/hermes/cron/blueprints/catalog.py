"""The curated catalog and the automation templates enabled for one profile.

A declaration is data, so opening the catalog never needs to execute a plugin.
The same typed fields drive the setup form, /blueprint and validation on submission.
"""
import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from hermes_plugin import Blueprint, BlueprintSlot

if TYPE_CHECKING:
    from hermes.core.home import Home

log = logging.getLogger("hermes.cron")
_DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
_PRESETS = {"everyday": "*", "weekdays": "1-5", "weekends": "0,6", "monday": "1"}


@dataclass(frozen=True, slots=True)
class Draft:
    name: str
    prompt: str
    schedule: str
    deliver: str
    skills: tuple[str, ...]


@cache
def builtins() -> tuple[Blueprint, ...]:
    """The 16 built-in templates and their product copy from main's cron/blueprint_catalog.py."""
    rows = json.loads(Path(__file__).with_name("builtin.json").read_text(encoding="utf-8"))
    result = []
    for row in rows:
        for slot in row["slots"]:
            slot["options"] = tuple(slot["options"])
        row["slots"] = tuple(BlueprintSlot(**slot) for slot in row["slots"])
        row["tags"], row["skills"] = tuple(row["tags"]), tuple(row["skills"])
        result.append(Blueprint(**row))
    return tuple(result)


def catalog(home: Home, environ: Mapping[str, str]) -> dict[str, Blueprint]:
    from hermes.plugins import has_any

    items = {item.key: item for item in builtins()}
    if not has_any(home):
        return items
    from hermes.cron.tool.schedule import parse
    from hermes.plugins.runtime.shared import shared

    for entry in shared(home, environ).enabled:
        if entry.manifest is None:
            continue
        for template in entry.manifest.blueprints:
            name = f"{entry.id}:{template.key}"
            if all(slot.default or slot.optional for slot in template.slots):
                try:
                    parse(fill(template, {}).schedule, UTC, datetime.now(UTC))
                except ValueError as error:
                    log.warning("Skipping invalid blueprint %s: %s", name, error)
                    continue
            items[name] = replace(template, key=name)
    return items


def fill(template: Blueprint, values: Mapping[str, str]) -> Draft:
    """Resolve named inputs once. Values are data, never a second format string."""
    unknown = values.keys() - {slot.name for slot in template.slots}
    if unknown:
        raise ValueError(f"Unknown fields: {', '.join(sorted(unknown))}")
    fields: dict[str, str] = {}
    for slot in template.slots:
        value = values.get(slot.name, slot.default)
        if value is None or not value.strip():
            if slot.optional:
                if slot.default:
                    fields[slot.name] = slot.default
                continue
            raise ValueError(f"Missing required value: {slot.name} ({slot.label})")
        if slot.strict and slot.options and value not in slot.options:
            raise ValueError(f"{slot.name} must be one of {', '.join(slot.options)}")
        if slot.type == "time" and not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", value.strip()):
            raise ValueError(f"Invalid time {value!r}. Use HH:MM (24h).")
        fields[slot.name] = value
    try:
        prompt = template.prompt_template.format_map(fields)
        schedule = _schedule(template.schedule_template, fields)
    except KeyError as missing:
        raise ValueError(f"Missing value for {missing}") from None
    return Draft(template.title, prompt, schedule, fields.get("deliver", template.deliver_default), template.skills)


def _schedule(template: str, fields: dict[str, str]) -> str:
    if fields.get("schedule"):
        return fields["schedule"]
    values = fields.copy()
    if "{hour}" in template or "{minute}" in template:
        try:
            at = datetime.strptime(fields["time"].strip(), "%H:%M")
        except ValueError:
            raise ValueError("Enter a time as HH:MM (24h).") from None
        values.update(hour=str(at.hour), minute=str(at.minute))
    if "{dow}" in template:
        if "day" in fields:
            day = fields["day"].lower()
            if day not in _DAYS:
                raise ValueError(f"Unknown day: {day}")
            values["dow"] = str(_DAYS.index(day))
        else:
            preset = fields.get("recurrence", "everyday").lower()
            if preset not in _PRESETS:
                raise ValueError(f"Unknown recurrence: {preset}")
            values["dow"] = _PRESETS[preset]
    if "{interval_min}" in template:
        every = fields["interval_min"].strip()
        if not every.isdecimal() or int(every) <= 0:
            raise ValueError("The interval must be a positive number of minutes.")
        values["interval_min"] = every
    return template.format_map(values)
