"""The identity of a conversation (`Address`) and the label `main` stored it under.

A chat (and, where the policy isolates senders, one sender in it) has one conversation per
profile. Its identity is an `Address`: the parts a conversation is told apart by, as a frozen
record compared field by field. Its label is the string `main` keyed it by in `gateway_routing`
and `sessions.session_key`: the raw parts joined with `:`, which `Address.label` reproduces byte
for byte, so every chat finds the conversation `main` stored for it and a user can go back.

The layout is `agent:<ns>:<platform>:<chat_type>[:<slack team>][:<chat_id>]` followed, in a DM,
by `[:<participant>][:<thread>]` and elsewhere by `[:<thread>][:<participant>]`. The join is not
injective: ids hold `:` (every Matrix id, Signal and SimpleX groups, Teams), a DM keyed by its
sender reads like a DM keyed by its chat id, a shared thread `t` like a participant `t` (GD-03).
So a label is never an identity and never parsed back: the route store resolves an address to its
label by comparing the origin stored under a label with the chat asking, and gives a newcomer whose
label is taken by another address a suffixed one (`inbound.routing.Router.resolve`).
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from hermes.gateway.types import ChatRef, Sender, ids

# Platforms whose chat ids are unique only within a workspace, so the key carries the workspace.
# Discord's guild is left out on purpose: `main` never keyed it and its keys must keep matching.
SCOPED = frozenset({"slack"})


@dataclass(frozen=True, slots=True)
class KeyPolicy:
    """`group_sessions_per_user` (default on) and `thread_sessions_per_user` (default off)."""

    group_per_user: bool = True
    thread_per_user: bool = False


POLICIES = tuple(KeyPolicy(g, t) for g in (True, False) for t in (False, True))


@dataclass(frozen=True, slots=True)
class Address:
    """What tells one conversation of a profile from another: the chat-type slot, the Slack team,
    the chat, the thread, and the participant when senders are isolated. Two chats are the same
    conversation exactly when their addresses are equal."""

    platform: str
    slot: str
    scope: str | None = None
    chat: str | None = None
    thread: str | None = None
    participant: str | None = None

    def parts(self, profile: str) -> list[str]:
        parts = [namespace(profile), self.platform, self.slot]
        parts += [p for p in (self.scope, self.chat) if p]
        user = [self.participant] if self.participant else []
        threads = [self.thread] if self.thread else []
        return parts + (user + threads if self.slot == "dm" else threads + user)

    def label(self, profile: str) -> str:
        """`main`'s session key for this conversation."""
        return ":".join(self.parts(profile))


def namespace(profile: str) -> str:
    """`agent:main` for the default profile; a profile literally named `main` becomes `main~`
    (`~` is outside the profile alphabet, so it is nobody else's name; `main` d82f9fa7f7)."""
    if profile in ("", "default"):
        return "agent:main"
    return "agent:main~" if profile == "main" else f"agent:{profile}"


def _address(platform: str, chat_type: str, chat_id: str, thread_id: str | None, prospective: str | None,
             scope_id: str | None, shared: bool, participant: str | None, policy: KeyPolicy) -> Address:
    dm = chat_type == "dm"
    thread = thread_id or (None if dm else prospective)
    slot = "thread" if thread and not thread_id else chat_type
    if dm:
        isolate = not chat_id
    else:
        isolate = policy.group_per_user and not (thread and not policy.thread_per_user) and not shared
    return Address(platform, slot, scope_id if platform in SCOPED and scope_id else None, chat_id or None,
                   thread or None, participant if isolate and participant else None)


def address(chat: ChatRef, sender: Sender, policy: KeyPolicy) -> Address:
    return _address(chat.platform, chat.chat_type.value, chat.chat_id, chat.thread_id, chat.prospective_thread_id,
                    chat.scope_id, chat.shared, sender.id_alt or sender.id, policy)


def stored_addresses(origin: Mapping[str, object]) -> Iterator[Address]:
    """The addresses a stored origin (`main`'s `SessionSource.to_dict()`, or ours) names under each
    key policy; nothing when it lacks what an address needs."""
    platform, chat_type = origin.get("platform"), origin.get("chat_type") or "dm"
    if not isinstance(platform, str) or not isinstance(chat_type, str):
        return

    def text(name: str) -> str | None:
        value = origin.get(name)
        return None if value is None or value == "" else str(value)

    participant = text("user_id_alt") or text("user_id")
    for policy in POLICIES:
        yield _address(platform, chat_type, text("chat_id") or "", text("thread_id"), text("prospective_thread_id"),
                       text("scope_id") or text("guild_id"), bool(origin.get("shared_session")), participant, policy)


def session_key(chat: ChatRef, sender: Sender, policy: KeyPolicy, profile: str) -> str:
    """The label `main` gives this chat's conversation: where resolution starts. The label a
    conversation actually has is the route store's answer (`Router.resolve`), which differs only
    when another conversation holds this one."""
    return address(chat, sender, policy).label(profile)


# DM "chats" every caller shares (one inbox per platform), and chat types whose one sender id stands for any caller.
_BROADCAST_DM = frozenset({"ntfy", "raft", "a2a"})
_NON_PERSONAL = frozenset({"webhook"})


def single_principal(chat: ChatRef, sender: Sender, policy: KeyPolicy) -> bool:
    """Whether the chat's conversation belongs to *sender* alone, so its session-wide security state (the `/yolo`
    bypass) reaches nobody else (`main`'s `is_single_principal_session`: the key's isolation rules, plus the chats
    keyed per chat that are not one person's)."""
    if chat.shared or chat.chat_type.value in _NON_PERSONAL:
        return False
    participant = sender.id_alt or sender.id
    if chat.is_dm:
        return chat.platform not in _BROADCAST_DM and bool(chat.chat_id or participant)
    if not participant:
        return False
    thread = chat.thread_id or chat.prospective_thread_id
    return policy.group_per_user and (policy.thread_per_user or not thread)


def isolates_sender(chat: ChatRef, policy: KeyPolicy) -> bool:
    """Whether the sender's id is part of the conversation's identity."""
    return address(chat, Sender(ids.user_id("-")), policy).participant is not None
