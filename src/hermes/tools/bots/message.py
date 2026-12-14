"""`message_agent`: a Bot Mode agent messages a teammate (`main`'s tools/message_agent_tool.py and the parts of
bots/dm_delivery.py, dm_coordination.py and failure_reasons.py that decide what is sent and to whom).

What is decided here, before any transport: the call is refused outside a Bot Chat on a Bot Mode install; a message
is required and, with its "Constraints:" and "Reply needed:" lines, at most 16000 characters; a comma-separated
target names up to 8 teammates, deduplicated by the destination each reaches (a friendly name that itself contains a
comma resolves whole); a target resolves to a folder id (`hermes` is the default profile while no profile holds that
name), case-insensitively, else to the one profile whose Bot Mode title or display name has that mention form (an
ambiguous one resolves to nothing); `<peer>/<agent>` and a bare registered peer go to that peer (a bare name that
also names a local bot is refused as ambiguous); messaging oneself is refused. What is sent is signed
"Message from 🤖 <name> (@<handle>): ", with "[no reply needed] " when no reply is wanted.

Every refusal is `{"error", "reason"}` (the closed reason vocabulary main's consumers read), with the teammates and
peers to pick from when the target was the problem.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from hermes.core.json import JsonObject, JsonValue
from hermes.store.sessions import SessionStore, open_state_reader
from hermes.tools.bots import relay
from hermes.tools.bots.roster import BOT_CHAT_TITLE, NO_REPLY_MARKER, Roster, alias_forms
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.types import ToolContext, ToolSpec

MESSAGE_MAX_CHARS = 16000
FAN_OUT_MAX = 8
SCHEMA: JsonObject = json.loads((Path(__file__).parent / "message_agent.json").read_text(encoding="utf-8"))
_PEER_TARGET = re.compile(r"^([a-z0-9][a-z0-9_-]{0,63})/([a-zA-Z0-9][a-zA-Z0-9_-]{0,63})$")
_LOCAL_TARGET = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_STATUS = r"(?:error code:?\s*|status(?:\s*code)?:?\s*|http\s*)"
_REASONS: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, re.IGNORECASE), code) for p, code in (
    (r"could not read this profile's [^(]+\(an internal profile-scoping bug"
     r"|served_profile_child_env\(inherit_credentials=true\)", "target_scope_unresolved"),
    (rf"authentication_error|invalid api key|{_STATUS}(?:401|403)\b", "provider_auth_or_access"),
    (rf"{_STATUS}402\b|out of funds|quota|balance", "provider_quota_limit"),
    (rf"{_STATUS}429\b|rate.?limit", "provider_rate_limit"),
    (rf"{_STATUS}5\d{{2}}\b|server[ _]?error|overloaded", "provider_server_error"),
    (r"context length|context_overflow|maximum context", "context_overflow"),
    (r"no llm provider configured|missing config|no access token", "missing_config"),
    (r"model .*(not found|does not exist)|model_not_found", "model_unavailable")))


def reason(text: str) -> str:
    """The closed reason code for an error text (`unknown` when nothing matches): main's classify_agent_error."""
    return next((code for pattern, code in _REASONS if text.strip() and pattern.search(text)), "unknown")


def refused(message: str, *, teammates: list[str] | None = None, peers: list[str] | None = None) -> str:
    out: JsonObject = {"error": message, "reason": reason(message)}
    if teammates is not None:
        out["teammates"] = list[JsonValue](teammates)
    if peers is not None:
        out["peers"] = list[JsonValue](peers)
    return json.dumps(out)


def envelope(message: object, constraints: object, expecting: object) -> str:
    """The request as the teammate reads it: the message, then its constraints and the reply owed, one per line."""
    pairs = (("Constraints", constraints), ("Reply needed", expecting))
    typed = [f"{label}: {str(value).strip()}" for label, value in pairs if str(value or "").strip()]
    return "\n\n".join([str(message or "").strip(), *(["\n".join(typed)] if typed else [])])


def wants_reply(value: object) -> bool:
    return str(value).strip().lower() not in ("false", "0", "no")


@dataclass(frozen=True, slots=True)
class Sender:
    """The calling bot and its install, resolved once per call."""

    roster: Roster
    peers: list[str]
    remote: list[relay.Agent] = field(default_factory=list)
    """The agents on the desktop's other connections (its relay roster)."""

    @property
    def me(self) -> str:
        return self.roster.me

    @property
    def teammates(self) -> list[str]:
        return [self.roster.handle(n) for n in self.roster.names if n != self.me]

    def refused(self, message: str) -> str:
        return refused(message, teammates=self.teammates, peers=self.peers)

    def signature(self, reply: bool) -> str:
        me = self.me
        return (f"Message from 🤖 {self.roster.display_name(me)} (@{self.roster.handle(me)}): "
                + ("" if reply else f"{NO_REPLY_MARKER} "))

    def local(self, target: str, *, aliases: bool = True) -> str | None:
        """The folder id *target* names: a handle or folder id, else (with *aliases*) the one profile whose friendly
        name has that mention form; None when it names none or several."""
        want = target.strip().lower()
        if not want:
            return None
        names = self.roster.names
        want = "default" if want == "hermes" and "hermes" not in names else want
        exact = next((n for n in names if n.lower() == want), None)
        if exact is not None or not aliases:
            return exact
        found = self.roster.aliases()
        hits = set().union(*(found.get(form, set()) for form in alias_forms(want) | {want}))
        return next(iter(hits)) if len(hits) == 1 else None

    def claims(self, target: str) -> set[str]:
        """Every local folder id *target* could name (an ambiguous friendly name counts every match)."""
        exact = self.local(target, aliases=False)
        if exact is not None:
            return {exact}
        found = self.roster.aliases()
        want = target.strip().lower()
        return set().union(*(found.get(form, set()) for form in alias_forms(want) | {want}))

    def destination(self, name: str) -> tuple[str, str]:
        """(transport, recipient) in delivery's order: a peer target first, then a local bot."""
        peer = _PEER_TARGET.match(name)
        if peer or name.lower() in self.peers:
            peer_name, profile = peer.groups() if peer else (name.lower(), "")
            return "peer", f"{peer_name}/{profile}".lower()
        if "@" in name:
            return "relay", name.lower()
        local = self.local(name)
        return ("local", local) if local is not None else ("unresolved", name.lower())

    def relayed(self, raw_target: str) -> Route | str | None:
        """The relay route *raw_target* names on another connection, its refusal, or None (main's
        `_try_relay_delivery` resolution)."""
        if not self.remote:
            return None
        match = relay.resolve(raw_target, self.remote)
        if match is None:
            return None
        if match == "ambiguous":
            want = raw_target.strip().lstrip("@").partition("@")[0].lower()
            named = zip(self.remote, relay.forms(self.remote, self.roster.taken()), strict=True)
            options = ", ".join(form for row, form in named if want in relay.resolve_forms(row))
            return refused(f"'{raw_target}' exists on several connected machines — disambiguate with one of: "
                           f"{options}.")
        return Route("relay", f"{match.connection_id}/{match.profile}", match.label)

    def targets(self, raw_target: str) -> list[str]:
        raw = str(raw_target or "").strip().lstrip("@")
        if "," not in raw or self.local(raw) is not None:
            return [raw] if raw else []
        named: dict[tuple[str, str], str] = {}
        for part in raw.split(","):
            name = part.strip().lstrip("@")
            if name:
                named.setdefault(self.destination(name), name)
        return list(named.values())


@dataclass(frozen=True, slots=True)
class Route:
    """Where one target's message goes: a local teammate's Bot Chat or a peer gateway's agent."""

    kind: str                          # "local", "peer" (a registered peer gateway) or "relay" (another connection)
    recipient: str                     # the folder id, or `<peer>` / `<peer>/<agent>`
    label: str                         # how acks name it: "@scribe", "@researcher on peer 'spark'"


def route(sender: Sender, raw_target: str) -> Route | str:
    """The route for one target, or the refusal (main's `_dispatch` checks, in its order)."""
    roster = sender.roster
    peer = _PEER_TARGET.match(raw_target)
    if peer or raw_target.lower() in sender.peers:
        peer_name, profile = peer.groups() if peer else (raw_target.lower(), None)
        if peer_name not in sender.peers:
            return sender.refused(f"No registered peer named '{peer_name}'.")
        claims = sender.claims(raw_target) - {sender.me} if peer is None else set()
        if claims:
            handles = sorted(h for h in (roster.handle(n) for n in claims) if h.lower() not in sender.peers)
            local = (" or ".join(f"@{h}" for h in handles) if handles
                     else "a friendly name of the local bot that no peer uses")
            return sender.refused(
                f"'{raw_target}' is ambiguous: it names both a local profile and a registered peer. "
                f"Use '{peer_name}/<agent>' for the peer, or {local} to reach it on this install.")
        return Route("peer", f"{peer_name}/{profile}" if profile else peer_name,
                     f"@{profile or peer_name} on peer '{peer_name}'")
    # A connection-qualified target ('hermes@mini') names a relay row outright (the form the relay hands out for a
    # colliding row); an '@' name no connection answers to still resolves locally.
    if "@" in raw_target.strip().lstrip("@") and (relayed := sender.relayed(raw_target)) is not None:
        return relayed
    resolved = sender.local(raw_target)
    if resolved is None and not _LOCAL_TARGET.match(raw_target) and "@" not in raw_target:
        return sender.refused(f"Invalid target: {raw_target!r}.")
    if (resolved is None or resolved == sender.me) and (relayed := sender.relayed(raw_target)) is not None:
        # Unknown here, or the same name on another connection (this gateway's default messaging the cloud's).
        return relayed
    if resolved == sender.me:
        return refused("You can't message yourself. Pick a teammate from the roster.")
    if resolved is None:
        return sender.refused(f"No teammate named '{raw_target}' on this install, on a connected machine, or on a "
                              "registered peer. Pick a name from the roster (roles are listed in your system prompt).")
    return Route("local", resolved, f"@{roster.handle(resolved)}")


Deliver = Callable[[Route, str, bool], JsonObject]
"""Send one signed message along a route (wake: whether a reply is wanted); the ack as main shapes it."""


@dataclass(frozen=True, slots=True)
class Gate:
    """The runtime's verdict on one call before anything is signed or sent (main's bot_chain.admit_send)."""

    refusal: str | None = None
    """Refuses the whole call."""
    refused: dict[str, str] = field(default_factory=dict)
    """A route's recipient -> why that one is not sent."""
    notify_only: frozenset[str] = frozenset()
    """Recipients whose message is a reply that needs no answer."""


class BotDoor(Protocol):
    """The live owner of the install's Bot Chats (the gateway serving every profile): it admits a message into a
    teammate's Bot Chat or hands it to a peer, and carries the reply back to the sender as its wake-up. The tool
    and the Bot Chat prompt section are offered only where a door exists."""

    def gate(self, routes: list[Route], body: str) -> Gate: ...

    def deliver(self, route: Route, text: str, reply: bool) -> JsonObject: ...

    def cancel(self, delivery: str, target: str) -> JsonObject: ...

UNAVAILABLE = ("canonical Bot Chat target is unavailable (profile authority is not ready) — the message was NOT "
               "sent; it is safe to resend once the target is up.")


def no_owner(route: Route, text: str, _reply: bool) -> JsonObject:
    """The answer when no live owner can admit the message into the teammate's Bot Chat (no gateway serves it
    here): nothing is sent, and a resend once it is up is safe (main admits local messages only that way)."""
    digest = hashlib.sha256(f"{route.kind}:{route.recipient}:{text}".encode()).hexdigest()
    return {"reason": "runtime_unavailable", "delivery_id": digest, "error": UNAVAILABLE}


def message_agent(sender: Sender, args: JsonObject, deliver: Deliver,
                  gate: Callable[[list[Route], str], Gate] | None = None) -> str:
    """The tool's answer for one call: an ack (one target) or `{status, fan_out: [...]}` (several), or a refusal."""
    if not str(args.get("message") or "").strip():
        return refused("message is required — compose what you want to say to that agent.")
    body = envelope(args.get("message"), args.get("constraints"), args.get("expecting"))
    if len(body) > MESSAGE_MAX_CHARS:
        return refused(f"message too long ({len(body)} chars > {MESSAGE_MAX_CHARS}). "
                       "Send the essentials; share large content as a file path instead.")
    targets = sender.targets(str(args.get("target") or ""))
    if not targets:
        return sender.refused("target is required.")
    if len(targets) > FAN_OUT_MAX:
        return refused(f"Too many targets ({len(targets)} > {FAN_OUT_MAX}); message the ones the task needs.")
    reply = wants_reply(args.get("expects_reply", True))
    routes = [route(sender, target) for target in targets]
    valid = [r for r in routes if isinstance(r, Route)]
    verdict = gate(valid, body) if gate is not None and valid else Gate()
    if verdict.refusal is not None:
        return refused(verdict.refusal)

    def send(found: Route) -> JsonObject:
        if found.recipient in verdict.refused:
            return json.loads(refused(verdict.refused[found.recipient])) | {"to": found.label}
        wants = reply and found.recipient not in verdict.notify_only
        return deliver(found, sender.signature(wants) + body, wants)

    if len(routes) == 1:
        found = routes[0]
        if isinstance(found, str):
            return found
        if found.recipient in verdict.refused:
            return refused(verdict.refused[found.recipient])
        return json.dumps(send(found))
    acks = [json.loads(r) | {"to": f"@{t}"} if isinstance(r, str) else send(r)
            for t, r in zip(targets, routes, strict=True)]
    return json.dumps({"status": "queued", "fan_out": acks})


NOT_BOT_CHAT = ("message_agent is only available in a Bot Mode 'Bot Chat' session. "
                "This session is not one; do not retry.")
NOT_MANAGED = "This install is not Bot-Mode-managed (no bot roster); message_agent is unavailable. Do not retry."


def tool(args: JsonObject, ctx: ToolContext) -> str:
    """The `message_agent` handler: the gate again (a forged call outside a Bot Chat is refused), then the call."""
    db = open_state_reader(ctx.home.path)
    try:
        row = SessionStore(db).row(ctx.session_id) if db is not None else None
    finally:
        if db is not None:
            db.close()
    if row is None or (row[0] or "").strip() != BOT_CHAT_TITLE:
        return refused(NOT_BOT_CHAT)
    roster = Roster.of(ctx.home)
    if not roster.managed:
        return refused(NOT_MANAGED)
    door = ctx.bots
    if door is None:
        return refused(UNAVAILABLE)
    if str(args.get("cancel") or "").strip():
        return json.dumps(door.cancel(str(args["cancel"]).strip(), str(args.get("target") or "")))
    return message_agent(Sender(roster, roster.peers(), relay.roster(ctx.home.path)), args, door.deliver, door.gate)


def with_message_agent(surface: ToolSurface) -> ToolSurface:
    """*surface* with `message_agent` after its tools: a Bot Chat's (main injects it there, in no toolset)."""
    if "message_agent" in surface.names:
        return surface
    spec = ToolSpec("message_agent", "bot_mode", SCHEMA, handler=tool)
    return replace(surface, tools=(*surface.tools, {"type": "function", "function": SCHEMA}),
                   specs=MappingProxyType({**surface.specs, "message_agent": spec}))
