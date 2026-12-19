"""The channel directory: the chats a profile's gateway can send to, by name (`main`'s
`gateway/channel_directory.py`). It lives in `<home>/channel_directory.json` (`{"updated_at", "platforms": {platform:
[{"id", "name", "type", "thread_id", "guild"?}]}}`), with the person's own names from `<home>/channel_aliases.json`
(`{platform: {chat id: name}}`) laid over it on every read. A one-off send (`hermes.gateway.outbound`) reads it to
turn a name (`discord:#ops`, `telegram:Alice`) into a chat id; `hermes send --list` shows it. The files are
`main`'s: a directory `main` wrote is read as it is."""

import dataclasses
import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes.core.fs import write_json

log = logging.getLogger("hermes.gateway.directory")

DIRECTORY = "channel_directory.json"
ALIASES = "channel_aliases.json"
REFRESH_EVERY = 300.0   # seconds between rebuilds while the gateway runs (`main`: every 5 minutes)
# Platforms whose conversations are never send targets (`_SKIP_SESSION_DISCOVERY`).
NOT_TARGETS = frozenset({"local", "api_server", "webhook"})


@dataclass(frozen=True, slots=True)
class Listed:
    """One target the directory lists: its chat id (with `:<thread>` for a topic), name, kind (`dm`, `group`,
    `channel`, `forum`; "" when unknown), thread, and the Discord server it is in ("" for none)."""

    id: str
    name: str
    kind: str = ""
    thread: str | None = None
    guild: str = ""

    @classmethod
    def read(cls, entry: Mapping[str, object]) -> Listed | None:
        chat, name, thread = entry.get("id"), entry.get("name"), entry.get("thread_id")
        if not isinstance(chat, str | int) or not isinstance(name, str):
            return None
        kind, guild = entry.get("type"), entry.get("guild")
        return cls(str(chat), name, kind if isinstance(kind, str) else "",
                   str(thread) if isinstance(thread, str | int) else None, guild if isinstance(guild, str) else "")


@dataclass(frozen=True, slots=True)
class Directory:
    updated_at: str | None
    platforms: dict[str, list[Listed]]


def _json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))   # a BOM a Windows editor left (main's pm-era fix)
    except (OSError, ValueError):
        return None


def load(home: Path) -> Directory:
    """The directory as written, the aliases laid over it; empty when there is none (or it does not parse)."""
    data = _json(home / DIRECTORY)
    raw = data.get("platforms") if isinstance(data, Mapping) else None
    platforms: dict[str, list[Listed]] = {}
    if isinstance(raw, Mapping):
        for name, entries in raw.items():
            if isinstance(entries, list):
                read = (Listed.read(entry) for entry in entries if isinstance(entry, Mapping))
                platforms[str(name)] = [entry for entry in read if entry is not None]
    updated = data.get("updated_at") if isinstance(data, Mapping) else None
    return Directory(updated if isinstance(updated, str) else None, alias(home, platforms))


def alias(home: Path, platforms: Mapping[str, list[Listed]]) -> dict[str, list[Listed]]:
    """*platforms* with the person's names (`channel_aliases.json`) laid over them: an aliased chat not listed yet
    gets an entry, so a new group is addressable by name before its first message (`_apply_channel_aliases`)."""
    named = {platform: list(entries) for platform, entries in platforms.items()}
    data = _json(home / ALIASES)
    if not isinstance(data, Mapping):
        return named
    for platform, names in data.items():
        if not isinstance(names, Mapping):
            continue
        entries = named.setdefault(str(platform), [])
        for chat, friendly in names.items():
            if not isinstance(friendly, str) or not friendly.strip():
                continue
            chat_id, name = str(chat), friendly.strip()
            if any(entry.id == chat_id for entry in entries):
                entries[:] = [dataclasses.replace(entry, name=name) if entry.id == chat_id else entry
                              for entry in entries]
            else:
                entries.append(Listed(chat_id, name, "group" if chat_id.endswith("@g.us") else "dm"))
    return named


def _query(value: str) -> str:
    return value.lstrip("#").strip().lower()


def label(platform: str, entry: Listed) -> str:
    """How `hermes send --list` names *entry* (`_channel_target_name`): `#name` for a Discord server channel,
    else `name (kind)`."""
    if platform == "discord":
        return f"#{entry.name}" if entry.guild else entry.name
    return f"{entry.name} ({entry.kind})" if entry.kind else entry.name


def resolve(home: Path, platform: str, name: str) -> str | None:
    """The chat id *name* names on *platform* (`resolve_channel_name`): an exact id, then an exact name or listed
    label (any case, `#` ignored), then a Discord `Server/channel`, then a name only one chat starts with."""
    entries = load(home).platforms.get(platform, [])
    raw = name.strip()
    if any(entry.id == raw for entry in entries):
        return raw
    query = _query(name)
    for entry in entries:
        if query in (_query(entry.name), _query(label(platform, entry))):
            return entry.id
    if "/" in query:
        server, channel = query.rsplit("/", 1)
        for entry in entries:
            if entry.guild.strip().lower() == server and _query(entry.name) == channel:
                return entry.id
    starting = [entry for entry in entries if _query(entry.name).startswith(query)]
    return starting[0].id if len(starting) == 1 else None


def listing(platforms: Mapping[str, list[Listed]]) -> str:
    """The directory as `hermes send --list` prints it (`format_directory_for_display`); a platform with no chats
    listed yet is still a target (its home channel, or an id)."""
    if not platforms:
        return "No messaging platforms connected or no channels discovered yet."
    lines = ["Available messaging targets:\n"]
    for platform, entries in sorted(platforms.items()):
        if not entries:
            lines += [f"{platform.title()}:",
                      f"  (no channels discovered yet — send directly with {platform}:<chat_id>, "
                      f"or bare '{platform}' for the home channel)"]
        elif platform == "discord":
            servers: dict[str, list[Listed]] = {}
            direct: list[Listed] = []
            for entry in entries:
                (servers.setdefault(entry.guild, []) if entry.guild else direct).append(entry)
            groups = [(f"Discord ({server}):", sorted(found, key=lambda e: e.name))
                      for server, found in sorted(servers.items())]
            if direct:
                groups.append(("Discord (DMs):", direct))
            for header, group in groups:
                lines.append(header)
                lines += [f"  discord:{label(platform, entry)}" for entry in group]
        else:
            lines.append(f"{platform.title()}:")
            lines += [f"  {platform}:{label(platform, entry)}" for entry in entries]
        lines.append("")
    lines.append('Use these as the "target" parameter when sending.')
    lines.append('Bare platform name (e.g. "telegram") sends to home channel.')
    return "\n".join(lines)


def from_chats(chats: Iterable[tuple[Mapping[str, Any], str]]) -> list[Listed]:
    """Targets from the chats a platform's conversations were with, deduplicated by chat (and topic), in the order
    given (`_entries_from_origins`): a topic is `<chat>:<thread>` named `<chat name> / <topic name>`."""
    listed: list[Listed] = []
    seen: set[str] = set()
    for origin, kind in chats:
        chat = origin.get("chat_id")
        if not chat:
            continue
        thread = origin.get("thread_id")
        target = f"{chat}:{thread}" if thread else str(chat)
        if target in seen:
            continue
        seen.add(target)
        base = origin.get("chat_name") or origin.get("user_name") or str(chat)
        name = f"{base} / {origin.get('chat_topic') or f'topic {thread}'}" if thread else str(base)
        listed.append(Listed(target, name, kind, str(thread) if thread else None))
    return listed


def write(home: Path, platforms: Mapping[str, list[Listed]]) -> None:
    """Save the directory (`main`'s file and fields; the aliases are applied on read, as there)."""
    body = {"updated_at": datetime.now().isoformat(), "platforms": {
        name: [{"id": entry.id, "name": entry.name, "type": entry.kind or None, "thread_id": entry.thread,
                **({"guild": entry.guild} if entry.guild else {})} for entry in entries]
        for name, entries in alias(home, platforms).items()}}
    try:
        write_json(home / DIRECTORY, body)
    except OSError as error:
        log.warning("Channel directory: failed to write: %s", error)
