"""The session key: the stored string that ties a chat to its conversation.

`main` stored these keys in `sessions.session_key` and `gateway_routing`, so they are users' data:
`session_key` reproduces `main`'s keys byte for byte for every id without `:` or `%`. The layout
is `agent:<ns>:<platform>:<chat_type>[:<slack team>][:<chat_id>]` followed, in a DM, by
`[:<participant>][:<thread>]` and elsewhere by `[:<thread>][:<participant>]`.

`main` joined raw ids with `:`, so a Matrix room `!a:example.org` produced a key nothing could tell
apart from other layouts (GD-03). Here a part holding `:` or `%` is percent-escaped, which changes
only keys `main` could not round-trip anyway. Nothing ever parses a key back: delivery reads the
route record (`ChatRef`), so the key needs only to be stable and distinct.

One collision the layout cannot avoid without changing every stored key: in a group, a shared
thread `t` and a per-user session of a sender whose id is `t` both end in `:<chat>:t`. Thread ids
and user ids come from disjoint ranges on every platform served today (Telegram topics are small
message ids, users are large ids), so the stored format is kept.
"""
from __future__ import annotations

from dataclasses import dataclass

from hermes.gateway.types import ChatRef, ChatType, Sender

# Platforms whose chat ids are unique only within a workspace, so the key carries the workspace.
# Discord's guild is left out on purpose: `main` never keyed it and its keys must keep matching.
SCOPED = frozenset({"slack"})


@dataclass(frozen=True, slots=True)
class KeyPolicy:
    """`group_sessions_per_user` (default on) and `thread_sessions_per_user` (default off)."""

    group_per_user: bool = True
    thread_per_user: bool = False


def namespace(profile: str) -> str:
    """`agent:main` for the default profile; a profile literally named `main` becomes `main~`
    (`~` is outside the profile alphabet, so it is nobody else's name)."""
    if profile in ("", "default"):
        return "agent:main"
    return "agent:main~" if profile == "main" else f"agent:{profile}"


def _part(text: str) -> str:
    if ":" not in text and "%" not in text:
        return text
    return text.replace("%", "%25").replace(":", "%3A")


def isolates_sender(chat: ChatRef, policy: KeyPolicy) -> bool:
    """Whether the sender's id is part of the key: a DM without a chat id falls back to the
    sender; a group isolates senders unless the chat is shared or (by default) in a thread."""
    if chat.is_dm:
        return not chat.chat_id
    thread = chat.thread_id or chat.prospective_thread_id
    return policy.group_per_user and not (thread and not policy.thread_per_user) and not chat.shared


def session_key(chat: ChatRef, sender: Sender, policy: KeyPolicy, profile: str) -> str:
    thread = chat.thread_id or (None if chat.is_dm else chat.prospective_thread_id)
    slot = ChatType.THREAD.value if thread and not chat.thread_id else chat.chat_type.value
    isolate = isolates_sender(chat, policy)
    participant = (sender.id_alt or sender.id) if isolate else None
    parts = [namespace(profile), chat.platform, slot]
    if chat.platform in SCOPED and chat.scope_id:
        parts.append(_part(chat.scope_id))
    if chat.chat_id:
        parts.append(_part(chat.chat_id))
    user = [_part(participant)] if participant else []
    threads = [_part(thread)] if thread else []
    parts += user + threads if chat.is_dm else threads + user
    return ":".join(parts)


def single_principal(chat: ChatRef, sender: Sender, policy: KeyPolicy) -> bool:
    """Whether the session belongs to its sender alone, so per-session security state (an
    approval bypass) cannot reach anyone else in the chat."""
    if chat.shared:
        return False
    participant = sender.id_alt or sender.id
    if chat.is_dm:
        return chat.platform not in {"ntfy", "raft", "a2a"} and bool(chat.chat_id or participant)
    if not participant:
        return False
    return policy.group_per_user and (policy.thread_per_user or not (chat.thread_id or chat.prospective_thread_id))
