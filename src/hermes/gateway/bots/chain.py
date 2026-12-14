"""Bot-to-bot chains in Bot Mode (main's agent/bot_chain.py, #137027 / #144789 / #95074): a hop count only the
runtime writes, the same ask twice in one chain refused, and the reply rule.

A person's message starts a chain. A turn started by a teammate's message runs at the hop its sender wrote (or one
past this conversation's own count), a wake that carries a teammate's answer is one more hop, and each
`message_agent` call from a bot turn is one more (a fan-out is one call, so its teammates share the hop). Past
`gateway.bot_loop_guard.max_hops` nothing is sent. A message to the bot whose message started this turn is a reply:
it goes notify-only unless `bot_replies_expect_reply`, and after a notify-only message from that bot the exchange is
over. `gateway.bot_loop_guard.enabled: false` turns all of it off.

State is per conversation and lives with the gateway (a restart starts every chain afresh, as main's process did);
an entry idle for `cooldown_seconds` is dropped.
"""

import hashlib
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import GatewayBotLoopGuardSection

LIMIT = ("This bot-to-bot exchange already reached its limit of {max_hops} messages (gateway.bot_loop_guard.max_hops), "
         "so nothing was sent. Do not retry; finish your turn and tell your user where it stands.")
OVER = ("That bot sent you a reply that needs no answer, so this exchange is over. Do not message them again in this "
        "turn; tell your user what you learned instead.")
REPEATED = ("You already sent this exact message to that bot in this exchange, so it was not sent again. Wait for "
            "their answer or say something new.")


@dataclass(frozen=True, slots=True)
class Author:
    """Who started a turn: the teammate whose message it answers, as the door recorded it."""

    id: str          # bot:<profile>
    hops: int
    reply: bool      # False: the message said it needs no answer


@dataclass(frozen=True, slots=True)
class Verdict:
    refusal: str | None = None
    """Refuses the whole call: nothing is sent."""
    hop: int = 1
    refused: dict[str, str] = field(default_factory=dict)
    """recipient -> why that one is not sent."""
    notify_only: frozenset[str] = frozenset()


@dataclass(slots=True)
class _Chain:
    request: str
    updated: float
    hops: int = 0
    sent: int = 0
    asks: set[tuple[str, str]] = field(default_factory=set)
    no_reply_from: str | None = None


class Chains:
    """The chains of one profile's conversations."""

    def __init__(self, settings: Callable[[], GatewayBotLoopGuardSection], clock: Callable[[], float] = time.monotonic):
        self._settings, self._clock = settings, clock
        self._lock = threading.Lock()
        self._chains: dict[str, _Chain] = {}

    def _turn(self, session: str, request: str, author: Author | None, wake: bool, now: float) -> _Chain | None:
        """The chain as of *request*, a turn of *session*: its start moves the chain once (main's on_turn_start)."""
        chain = self._chains.get(session)
        if chain is not None and chain.request == request:
            return chain
        if author is not None:
            chain = chain or _Chain(request, now)
            chain.hops = max(chain.hops + 1, author.hops)
            chain.sent = max(chain.sent, chain.hops)
            chain.no_reply_from = None if author.reply else author.id
        elif wake and chain is not None:
            if chain.sent > chain.hops:
                chain.hops = chain.sent = chain.sent + 1
            chain.no_reply_from = None
        else:
            self._chains.pop(session, None)   # a person spoke: a new chain starts with their message
            return None
        chain.request = request
        self._chains[session] = chain
        return chain

    def admit(self, session: str, request: str, author: Author | None, wake: bool, recipients: Sequence[str],
              body: str) -> Verdict:
        """Check one call to *recipients* (`bot:<profile>` / `peer:<name>`); admitted ones reserve their ask."""
        settings = self._settings()
        if not settings.enabled:
            return Verdict()
        digest = hashlib.sha256(" ".join(body.split()).encode()).hexdigest()
        now = self._clock()
        with self._lock:
            for stale in [k for k, c in self._chains.items() if now - c.updated > settings.cooldown_seconds]:
                del self._chains[stale]
            chain = self._turn(session, request, author, wake, now) or self._chains.setdefault(
                session, _Chain(request, now))
            bot_turn = chain.hops > 0
            hop = chain.sent + 1 if bot_turn else 1
            if hop > settings.max_hops:
                return Verdict(refusal=LIMIT.format(max_hops=settings.max_hops))
            refused: dict[str, str] = {}
            notify_only: set[str] = set()
            for recipient in recipients:
                ask = (recipient, digest)
                replying = author is not None and recipient == author.id
                if replying and chain.no_reply_from == recipient:
                    refused[recipient] = OVER
                elif bot_turn and ask in chain.asks:
                    refused[recipient] = REPEATED
                else:
                    chain.asks.add(ask)
                    if replying and not settings.bot_replies_expect_reply:
                        notify_only.add(recipient)
            if len(refused) < len(recipients):
                chain.sent = max(chain.sent, hop)
            chain.updated = now
            return Verdict(hop=hop, refused=refused, notify_only=frozenset(notify_only))

    def release(self, session: str, recipient: str, body: str) -> None:
        """Nothing reached *recipient*: a retry is not a repeated ask."""
        digest = hashlib.sha256(" ".join(body.split()).encode()).hexdigest()
        with self._lock:
            chain = self._chains.get(session)
            if chain is not None:
                chain.asks.discard((recipient, digest))


def settings_of(home: Path, environ: Mapping[str, str]) -> Callable[[], GatewayBotLoopGuardSection]:
    """`gateway.bot_loop_guard` of the profile at *home*, read at each call (an edit applies without a restart);
    the defaults when config.yaml cannot be read, as main."""
    def read() -> GatewayBotLoopGuardSection:
        try:
            return ConfigStore(home).load(lookup=environ.get).view(GatewayBotLoopGuardSection)
        except (OSError, Unreadable):
            return GatewayBotLoopGuardSection.parse({})
    return read
