"""Bot Mode's relay between the desktop's connections: an agent on one gateway messages an agent on another, with
the desktop carrying the message, since it holds a socket to every connection (main's bots/relay.py).

Plain files under the sending profile's home, in main's layout, so an upgraded install keeps what was in flight:
`bot_relay/roster.json` (the agents on the OTHER connections, pushed by the desktop), `outbox/` (envelopes waiting
for the desktop), `claimed/` (taken by a drain, handed out again on every drain until their reply lands) and
`replies/` (one per envelope, written back by the desktop). An id names one delivery end to end: the target admits
one turn per id, so a replayed envelope never runs twice.
"""

import contextlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from hermes.core import fs
from hermes.core.json import JsonObject
from hermes.tools.bots.terms import alias_forms
from hermes.tools.bots.terms import reason as classify

RELAY_DIR = "bot_relay"
ROSTER, OUTBOX, CLAIMED, REPLIES = "roster.json", "outbox", "claimed", "replies"

TURN_WAIT = 120
ENVELOPE_TTL = 900
"""`bot_mode.envelope_ttl_seconds`: an envelope the desktop has not drained by then is refused `queued_expired`."""
DESKTOP_DELIVER_TIMEOUT = TURN_WAIT + 600 * 2 + 180
"""main's RELAY_DELIVER_TIMEOUT_MS: the desktop's budget for one `bot_relay.deliver`."""
REOFFER_AFTER = DESKTOP_DELIVER_TIMEOUT + 60
REPLY_WAIT = REOFFER_AFTER + DESKTOP_DELIVER_TIMEOUT + 60
"""How long a sender waits for a relayed reply; past it the drain answers `delivery_timeout` for good."""
STALE_AFTER = 6 * 3600
ROSTER_FRESH = 600
"""Only a roster pushed this recently proves an agent offline (the desktop re-pushes every minute)."""

HANDLE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
ENVELOPE_ID = re.compile(r"^[0-9a-f]{32}$")
_STAMP = re.compile(r"^(Message from 🤖 .+? \(@)([A-Za-z0-9_-]+)(\): )", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Agent:
    """An agent on another connection, as the desktop reports it."""

    profile: str
    handle: str
    connection_id: str
    connection_label: str = ""
    title: str = ""
    description: str = ""
    online: bool | None = None
    """None: unknown, so a message to it is queued (fail open)."""

    def json(self) -> JsonObject:
        out: JsonObject = {"profile": self.profile, "handle": self.handle, "connection_id": self.connection_id,
                           "connection_label": self.connection_label, "title": self.title,
                           "description": self.description}
        if self.online is not None:
            out["online"] = self.online
        return out

    @property
    def label(self) -> str:
        return f"@{self.handle} on {self.connection_label or self.connection_id}"


def agent(row: object) -> Agent | None:
    """A validated roster row, or None (rows come from the desktop: untrusted)."""
    if not isinstance(row, dict):
        return None
    profile = str(row.get("profile") or "").strip()
    handle = str(row.get("handle") or "").strip().lstrip("@") or ("hermes" if profile == "default" else profile)
    connection = str(row.get("connection_id") or "").strip()
    if not profile or not connection or not all(HANDLE.match(v) for v in (handle, profile, connection)):
        return None
    online = row.get("online")
    return Agent(profile, handle, connection, str(row.get("connection_label") or "").strip()[:80],
                 str(row.get("title") or "").strip()[:120], " ".join(str(row.get("description") or "").split())[:160],
                 online if isinstance(online, bool) else None)


def _base(home: Path) -> Path:
    base = home / RELAY_DIR
    for sub in (OUTBOX, CLAIMED, REPLIES):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


def _write(path: Path, value: object, *, sort_keys: bool = False) -> None:
    fs.atomic_write(path, json.dumps(value, ensure_ascii=False, sort_keys=sort_keys), mode=0o600)


def _read(path: Path) -> dict[str, object] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_roster(home: Path, rows: object, now: float) -> int:
    """Replace the roster with the valid rows of *rows* (one per connection and profile); their number."""
    by_key: dict[tuple[str, str], Agent] = {}
    for row in filter(None, map(agent, rows if isinstance(rows, list) else [])):
        by_key.setdefault((row.connection_id, row.profile), row)
    cleaned = [by_key[key].json() for key in sorted(by_key)]
    _write(_base(home) / ROSTER, {"updated_at": int(now), "agents": cleaned}, sort_keys=True)
    return len(cleaned)


def roster(home: Path) -> list[Agent]:
    data = _read(home / RELAY_DIR / ROSTER)
    rows = data.get("agents") if data else None
    return [a for a in map(agent, rows) if a] if isinstance(rows, list) else []


def live_roster(home: Path, now: float) -> list[Agent]:
    """The roster while a desktop keeps it current (pushed within `ROSTER_FRESH`; main's desktop re-pushes every
    minute), else none: an agent no desktop carries messages to is never offered or addressed. A roster file left
    by an earlier install, with no desktop draining the outbox, would queue messages nothing ever delivers."""
    try:
        age = now - (home / RELAY_DIR / ROSTER).stat().st_mtime
    except OSError:
        return []
    return roster(home) if age <= ROSTER_FRESH else []


def _ids(row: Agent) -> set[str]:
    return {row.handle.lower(), row.profile.lower()}


def _aliases(row: Agent) -> set[str]:
    return _ids(row) | alias_forms(row.title)


def resolve_forms(row: Agent) -> set[str]:
    """Every bare form that addresses *row*: its handle, its profile and its title's mention forms."""
    return _aliases(row)


def resolve(raw_target: str, rows: list[Agent]) -> Agent | Literal["ambiguous"] | None:
    """The row a bare handle, profile or title slug names across connections, or `<form>@<connection>`; an exact
    handle or profile beats a title slug (main's resolve_remote_target)."""
    want, at, connection = (p.strip() for p in str(raw_target or "").strip().lstrip("@").partition("@"))
    if not want or (at and not connection):
        return None
    want = want.lower()
    scoped = [r for r in rows if not connection or r.connection_id.lower() == connection.lower()]
    matches = [r for r in scoped if want in _ids(r)] or [r for r in scoped if want in _aliases(r)]
    if not matches:
        return None
    return matches[0] if len(matches) == 1 else "ambiguous"


def _title_slug(row: Agent) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", row.title.strip().lower()).strip("-")
    return slug if slug in alias_forms(row.title) else ""


def forms(rows: list[Agent], taken: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """One unambiguous target per row, shortest first: the bare handle, else the title slug, else
    `handle@connection`; a form a local profile answers to (*taken*) is never offered (main's remote_target_forms)."""
    local = {form.lower() for form in taken}
    id_claims: dict[str, int] = {}
    alias_claims: dict[str, int] = {}
    for row in rows:
        for form in _ids(row):
            id_claims[form] = id_claims.get(form, 0) + 1
        for form in _aliases(row):
            alias_claims[form] = alias_claims.get(form, 0) + 1

    def form(row: Agent) -> str:
        for candidate, claims in ((row.handle, id_claims), (_title_slug(row), alias_claims)):
            if candidate and candidate.lower() not in local and claims.get(candidate.lower(), 0) == 1:
                return candidate
        return f"{row.handle}@{row.connection_id}"

    return [form(row) for row in rows]


def qualify_stamp(message: str, from_handle: str, from_connection: str, rows: list[Agent],
                  taken: set[str] | frozenset[str] = frozenset()) -> str:
    """The relayed message with its `Message from 🤖 <name> (@<handle>):` stamp naming the sender as THIS gateway
    can reply to it: a relayed `@hermes` is another machine's default (#103731)."""
    handle, connection = from_handle.strip().lstrip("@"), from_connection.strip()
    match = _STAMP.match(message)
    if not match or not connection or not HANDLE.match(handle) or not HANDLE.match(connection):
        return message
    named = dict(zip(((r.connection_id.lower(), r.handle.lower()) for r in rows), forms(rows, taken), strict=True))
    form = named.get((connection.lower(), handle.lower())) or f"{handle}@{connection}"
    return f"{match.group(1)}{form}{match.group(3)}{message[match.end():]}"


def liveness(home: Path, target: Agent, now: float) -> bool | None:
    """True / False / None (unknown): offline is `online: false`, or absent from a fresh roster."""
    try:
        age = now - (home / RELAY_DIR / ROSTER).stat().st_mtime
    except OSError:
        return None
    rows = roster(home) if age <= ROSTER_FRESH else []
    if not rows:
        return None
    row = next((r for r in rows if (r.connection_id, r.profile) == (target.connection_id, target.profile)), None)
    return False if row is None else row.online


class Offline(Exception):
    """The target is offline for sure: nothing was queued."""

    reason = "runtime_offline"


@dataclass(frozen=True, slots=True)
class Envelope:
    id: str
    created_at: int
    from_profile: str
    from_handle: str
    target_connection: str
    target_profile: str
    target_handle: str
    message: str

    def json(self) -> JsonObject:
        return {"id": self.id, "created_at": self.created_at, "canonical_delivery_v1": True,
                "from_profile": self.from_profile, "from_handle": self.from_handle,
                "target_connection": self.target_connection, "target_profile": self.target_profile,
                "target_handle": self.target_handle, "message": self.message}


def _envelope(raw: dict[str, object] | None) -> Envelope | None:
    if raw is None or not ENVELOPE_ID.match(str(raw.get("id") or "")):
        return None
    try:
        created = int(float(str(raw.get("created_at") or 0)))
    except ValueError:
        return None
    return Envelope(str(raw["id"]), created, *(str(raw.get(key) or "") for key in (
        "from_profile", "from_handle", "target_connection", "target_profile", "target_handle", "message")))


def enqueue(home: Path, target: Agent, message: str, sender: str, handle: str, now: float,
            ident: str | None = None) -> Envelope:
    """Queue *message* for the desktop to carry to *target*. Raises `Offline` without writing when the target is
    known to be offline; an envelope already queued under *ident* is answered as it is."""
    if liveness(home, target, now) is False:
        raise Offline(f"{target.label} is offline right now — the message was NOT queued. Try again once that "
                      "machine reconnects to the Desktop.")
    base = _base(home)
    envelope = Envelope(ident or uuid.uuid4().hex, int(now), sender, handle, target.connection_id, target.profile,
                        target.handle, message)
    for sub in (OUTBOX, CLAIMED):
        if (found := _envelope(_read(base / sub / f"{envelope.id}.json"))) is not None:
            return found
    _write(base / OUTBOX / f"{envelope.id}.json", envelope.json())
    return envelope


def _queued_at(path: Path) -> tuple[float, str]:
    with contextlib.suppress(OSError):
        return path.stat().st_mtime, path.name
    return 0.0, path.name


def drain(home: Path, now: float, ttl: float = ENVELOPE_TTL) -> list[Envelope]:
    """Every envelope the desktop should carry now, oldest first: the newly queued ones (claimed, so a second drain
    cannot hand them out as new) and every claimed one whose reply has not landed. One past its TTL in the outbox is
    answered `queued_expired`; one claimed longer than the sender waits is answered `delivery_timeout`."""
    base = _base(home)
    _sweep(base, now)
    out: list[tuple[tuple[float, str], Envelope]] = []
    for path in sorted((base / OUTBOX).glob("*.json"), key=_queued_at):
        envelope = _envelope(_read(path))
        if envelope is not None and ttl > 0 and now - envelope.created_at > ttl:
            with contextlib.suppress(ValueError):
                write_reply(home, envelope.id, reason="queued_expired", error=(
                    f"queued message to @{envelope.target_handle or '?'} on {envelope.target_connection or '?'} "
                    f"expired after {int(ttl)}s waiting for the Desktop to drain it — it was NOT delivered. "
                    "Resend once the Desktop reconnects."))
            path.unlink(missing_ok=True)
            continue
        order = _queued_at(path)
        claimed = base / CLAIMED / path.name
        with contextlib.suppress(OSError):
            os.replace(path, claimed)   # atomic claim; the rename keeps the enqueue time
            if (found := _envelope(_read(claimed))) is not None:
                out.append((order, found))
    seen = {envelope.id for _order, envelope in out}
    for path in sorted((base / CLAIMED).glob("*.json"), key=_queued_at):
        if (base / REPLIES / path.name).exists():
            continue
        envelope = _envelope(_read(path))
        if envelope is None or envelope.id in seen:
            continue
        if now - envelope.created_at > REPLY_WAIT:
            write_reply(home, envelope.id, reason="delivery_timeout", error=(
                f"no reply from @{envelope.target_handle or '?'} on {envelope.target_connection or '?'} within "
                f"{REPLY_WAIT}s of sending — the Desktop picked the message up but never reported a delivery. It "
                "will not be retried; resend if it matters."))
            continue
        out.append((_queued_at(path), envelope))
    return [envelope for _order, envelope in sorted(out, key=lambda pair: pair[0])]


@dataclass(frozen=True, slots=True)
class Reply:
    reply: str
    error: str
    reason: str


def write_reply(home: Path, ident: str, *, reply: str = "", error: str = "", reason: str = "") -> None:
    """Keep the answer to envelope *ident*; the first one stands (a replayed envelope's second answer is a duplicate
    or a late timeout, never a truer one)."""
    if not ENVELOPE_ID.match(ident):
        raise ValueError(f"invalid envelope id: {ident!r}")
    path = _base(home) / REPLIES / f"{ident}.json"
    if path.exists():
        return
    if not reason and error:
        reason = classify(error)
    _write(path, {"id": ident, "at": int(time.time()), "reply": reply, "error": error, "reason": reason})


def read_reply(home: Path, ident: str) -> Reply | None:
    raw = _read(home / RELAY_DIR / REPLIES / f"{ident}.json") if ENVELOPE_ID.match(ident) else None
    if raw is None:
        return None
    return Reply(str(raw.get("reply") or ""), str(raw.get("error") or ""), str(raw.get("reason") or ""))


def _sweep(base: Path, now: float) -> None:
    """Envelopes and replies older than six hours are leftovers of a closed desktop: they hold message text."""
    for sub in (CLAIMED, REPLIES, OUTBOX):
        for path in (base / sub).glob("*.json"):
            with contextlib.suppress(OSError):
                if now - path.stat().st_mtime > STALE_AFTER:
                    path.unlink()
