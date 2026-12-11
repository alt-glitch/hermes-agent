"""Who may talk to the agent: one decision for every adapter (GD-14).

Built once per platform from the profile's settings and secrets; adapters never parse allowlists.
The order is `main`'s (`gateway/authz_mixin.py:881-950`):

0. A trusted platform (its adapter authenticated the inbound: a signed webhook, a Graph
   notification, an A2A peer; `main` authorized these unconditionally, authz_mixin.py:888-890)
   is allowed as an event source (`Verdict.EVENTS`), not as a person: its text is never a
   command, a button press or the answer to an approval (the payload's author is not the user).
1. A group or channel whose chat id is in `<P>_GROUP_ALLOWED_CHATS` (or `group_allowed_chats`) is
   allowed for everyone in it.
2. No sender id: denied.
3. `<P>_ALLOW_ALL_USERS` true: allowed.
4. A user approved by pairing: allowed.
5. The union of `<P>_ALLOWED_USERS`, `GATEWAY_ALLOWED_USERS` (and `<P>_GROUP_ALLOWED_USERS` in a
   group) allows its exact ids, or everyone when it holds `*`. With none of them set,
   `GATEWAY_ALLOW_ALL_USERS` allows everyone; otherwise everyone is denied (a DM then gets a
   pairing code, unless `unauthorized_dm_behavior` or an allowlist says otherwise).

Where the platform's ids are case-insensitive (`PlatformSpec.fold_ids`: email addresses, IRC
nicks), list entries and sender ids are compared ASCII-lowercased, as `main` compared them.
"""
from __future__ import annotations

import enum
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.scalars import parse_bool
from hermes.gateway.config import PlatformSettings
from hermes.gateway.types import ChatRef, Sender


class Verdict(enum.Enum):
    ALLOW = "allow"     # a person the lists or pairing allow
    EVENTS = "events"   # an authenticated event source: admitted as text only
    DENY = "deny"


def id_list(value: Any) -> frozenset[str]:
    """A list as users write it: CSV, a YAML list, or a JSON list in a string."""
    if value is None or value is False:
        return frozenset()
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                return id_list(parsed)
        return frozenset(part.strip() for part in text.split(",") if part.strip())
    if isinstance(value, Iterable):
        return frozenset(str(item).strip() for item in value if str(item).strip())
    return frozenset({str(value).strip()})


@dataclass(frozen=True, slots=True)
class Access:
    allow_all: bool
    users: frozenset[str]
    group_users: frozenset[str]
    group_chats: frozenset[str]
    any_list: bool
    gateway_allow_all: bool
    approved: Callable[[str], bool]
    fold: bool = False
    trusted: bool = False

    @classmethod
    def build(cls, settings: PlatformSettings, prefix: str, approved: Callable[[str], bool], *, fold: bool = False,
              trusted: bool = False) -> Access:
        env, extra = settings.secrets, settings.extra

        def listed(name: str, *keys: str, people: bool = True) -> frozenset[str]:
            found = id_list(env.get(name))
            for key in keys:
                found |= id_list(extra.get(key))
            return frozenset(_lower(i) for i in found) if fold and people else found   # chat ids stay exact

        users = listed(f"{prefix}_ALLOWED_USERS", "allow_from", "allowed_users") | listed("GATEWAY_ALLOWED_USERS")
        group_users = listed(f"{prefix}_GROUP_ALLOWED_USERS", "group_allow_from")
        group_chats = listed(f"{prefix}_GROUP_ALLOWED_CHATS", "group_allowed_chats", people=False)
        return cls(allow_all=_truthy(env, f"{prefix}_ALLOW_ALL_USERS"), users=users, group_users=group_users,
                   group_chats=group_chats, any_list=bool(users or group_users or group_chats),
                   gateway_allow_all=_truthy(env, "GATEWAY_ALLOW_ALL_USERS"), approved=approved, fold=fold,
                   trusted=trusted)

    def decide(self, chat: ChatRef, sender: Sender) -> Verdict:
        if self.trusted:
            return Verdict.EVENTS
        if not chat.is_dm and chat.chat_id in self.group_chats:
            return Verdict.ALLOW
        if not sender.id:
            return Verdict.DENY
        ids = {sender.id} | ({sender.id_alt} if sender.id_alt else set())
        if self.allow_all or self.approved(sender.id):
            return Verdict.ALLOW
        if self.fold:
            ids = {_lower(i) for i in ids}
        if not self.any_list:
            return Verdict.ALLOW if self.gateway_allow_all else Verdict.DENY
        allowed = self.users | (self.group_users if not chat.is_dm else frozenset())
        return Verdict.ALLOW if "*" in allowed or ids & allowed else Verdict.DENY


def _lower(text: str) -> str:
    """ASCII lower case only, as `main` folded (`str.lower` would also fold non-ASCII letters)."""
    return text.translate(_ASCII_LOWER)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _truthy(env: Mapping[str, str], name: str) -> bool:
    return parse_bool(env.get(name), default=False)
