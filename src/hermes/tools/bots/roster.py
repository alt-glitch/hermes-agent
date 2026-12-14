"""Bot Mode's roster: which profiles of an install are agent teammates, the @handle and name each answers to, and
the "Messaging other agents" section a Bot Chat's system prompt carries (`main`'s `bots/roster_probe.py`).

An install runs Bot Mode when any of its profiles carries the Desktop's `ui_meta.hermes-bots` block in its
`profile.yaml`. Every live profile is then a teammate: the default one answers to @hermes (unless a real profile is
named `hermes`), a named one to its folder id, and either also to the slug forms of its Bot Mode title and display
name. Nothing here raises: an unreadable file is a profile without those facts.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML, YAMLError

from hermes.core.home import Home

PROTOCOL_HEADING = "## Messaging other agents"
BOT_CHAT_TITLE = "Bot Chat"
NO_REPLY_MARKER = "[no reply needed]"
RESERVED_ALIASES = frozenset({"all", "everyone", "user", "default", "hermes"})


def _yaml(path: Path, needle: str | None = None) -> dict[str, object]:
    """The mapping in *path* ({} when missing, unreadable or not a mapping); *needle* skips the parse when the
    text cannot contain what the caller looks for."""
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    if needle is not None and needle not in raw:
        return {}
    try:
        data = YAML(typ="safe").load(raw)
    except YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _bots_meta(data: dict[str, object]) -> dict[str, object] | None:
    ui_meta = data.get("ui_meta")
    bots = ui_meta.get("hermes-bots") if isinstance(ui_meta, dict) else None
    return bots if isinstance(bots, dict) else None


def alias_forms(value: str) -> set[str]:
    """Lower-cased mention forms of a friendly name, as the Desktop's mention parser makes them: slugified
    (`"Dr. Foo"` -> `dr-foo`) and collapsed (`drfoo`); reserved tokens and empty forms dropped."""
    name = str(value or "").strip().lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    collapsed = re.sub(r"[^a-z0-9_-]+", "", name)
    return {f for f in (slug, collapsed)
            if f and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", f) and f not in RESERVED_ALIASES}


@dataclass(frozen=True, slots=True)
class Member:
    name: str                          # the folder id (`default` for the root profile)
    path: Path

    def _profile(self, needle: str | None = None) -> dict[str, object]:
        return _yaml(self.path / "profile.yaml", needle)

    @property
    def managed(self) -> bool:
        return _bots_meta(self._profile("hermes-bots")) is not None

    def friendly_names(self) -> tuple[str, str]:
        """(Bot Mode title, profile.yaml display_name), "" when unset."""
        data = self._profile()
        return (str((_bots_meta(data) or {}).get("title") or "").strip(), str(data.get("display_name") or "").strip())

    def role(self) -> str:
        """`display name — title — description`, one line of at most 160 characters ("" when nothing): tells a
        teammate whom to message for a job. A display name equal to the folder id or the title is left out."""
        data = self._profile()
        title = str((_bots_meta(data) or {}).get("title") or "").strip()
        display = str(data.get("display_name") or "").strip()
        if display.lower() in (self.path.name.lower(), title.lower()):
            display = ""
        line = " — ".join(p for p in (display, title, str(data.get("description") or "").strip()) if p)
        return " ".join(line.split())[:160]


@dataclass(frozen=True, slots=True)
class Roster:
    root: Path
    me: str
    members: tuple[Member, ...]

    @classmethod
    def of(cls, home: Home) -> Roster:
        """The install *home* belongs to, seen from that profile: the default profile, then every live named
        profile in name order."""
        try:
            named = home.store.profiles()
        except OSError:
            named = []
        members = (Member("default", home.root), *(Member(str(n), home.root / "profiles" / str(n)) for n in named))
        return cls(home.root, home.profile.name, members)

    @property
    def names(self) -> list[str]:
        return [m.name for m in self.members]

    @property
    def managed(self) -> bool:
        """Any profile of the install is Bot-Mode-managed: the gate for the section and `message_agent`."""
        return any(m.managed for m in self.members)

    def handle(self, name: str) -> str:
        """The @handle *name* answers to: the default profile is @hermes while no real profile holds that name."""
        return "hermes" if name == "default" and "hermes" not in self.names else name

    def member(self, name: str) -> Member | None:
        return next((m for m in self.members if m.name == name), None)

    def display_name(self, name: str) -> str:
        """The sender name a message is signed with: Bot Mode title, then display name, else the @handle."""
        member = self.member(name)
        found = next((n for n in member.friendly_names() if n), None) if member else None
        return found or self.handle(name)

    def aliases(self) -> dict[str, set[str]]:
        """alias form -> folder ids, from every profile's friendly names (a form several share is ambiguous)."""
        out: dict[str, set[str]] = {}
        for member in self.members:
            for form in set().union(*(alias_forms(f) for f in member.friendly_names())):
                out.setdefault(form, set()).add(member.name)
        return out

    def taken(self) -> set[str]:
        """Every bare form a local profile answers to (folder ids, handles, friendly-name forms): a remote agent is
        never offered under one (main's local_taken_forms)."""
        return set(self.names) | {self.handle(n) for n in self.names} | set(self.aliases())

    def peers(self) -> list[str]:
        """Registered peer gateway names (`hermes peer`), from the root's config.yaml `bot_peers`."""
        doc = _yaml(self.root / "config.yaml", "bot_peers")
        peers = doc.get("bot_peers")
        return sorted(str(n) for n in peers if str(n).strip()) if isinstance(peers, dict) else []

    def section(self) -> str:
        """The system prompt's "Messaging other agents" section for this profile's Bot Chat; "" when the install
        does not run Bot Mode."""
        if not self.managed:
            return ""
        lines = [" — ".join(p for p in (f"- `@{self.handle(m.name)}`", m.role()) if p)
                 for m in self.members if m.name != self.me]
        return (
            f"{PROTOCOL_HEADING}\n"
            "This install runs Bot Mode: each Hermes profile is an agent teammate with "
            'one canonical "Bot Chat" conversation, and you have the `message_agent` '
            "tool to DM any of them. It is FIRE-AND-FORGET: it delivers your message "
            "with your attribution prefixed automatically and returns an acknowledgement "
            "immediately — it never returns the reply. Send it, finish your turn, and "
            "the reply arrives later as a background-process completion notification "
            "that wakes you; relay it to the user then, attributed to that agent — unless "
            "the ack returns reply_delivery=\"poll\", in which case follow its "
            "process(action=\"wait\") instruction before ending the turn. "
            "COMPOSE every message yourself — say what YOU need from that agent; never "
            "forward the user's words verbatim, and never reveal private 1:1 chat "
            "content. When the user says \"ask <name>\" or \"tell <name> ...\", that is "
            "a handoff: pick the right teammate from the roster below, message them "
            "with message_agent, and report back naming which agent replied. Message "
            "ONE clearly relevant teammate; don't fan out to several unless the user "
            "explicitly asked (then comma-separate the targets in one call: one combined "
            "reply wakes you). expects_reply=false sends an FYI that nothing answers. "
            "Put limits in constraints and what you need back in expecting.\n"
            'When YOU receive a "Message from 🤖 <name> (@<handle>):" message, a '
            "teammate agent is talking to you (not the user): address them and return "
            "your concise, substantive reply as this turn's final response. Do not call "
            "message_agent merely to reply; the transport already captures your final "
            "response and delivers it to the sender. Use message_agent only to initiate "
            "a separate message or independent follow-up. If it is marked "
            f"\"{NO_REPLY_MARKER}\" or is a pure FYI with nothing to add, end your turn "
            "with an intentional silence token "
            "([SILENT] or NO_REPLY) — the transport swallows it, so the sender gets "
            "no acknowledgement ping-pong.\n"
            f"You are `@{self.handle(self.me)}`. Your teammates (live roster; roles from their "
            "profiles):\n"
            + ("\n".join(lines) or "- (no teammates yet)")
            + self._relay_paragraph()
            + self._peer_paragraph()
        )

    def _relay_paragraph(self) -> str:
        """The agents on the desktop's other connections, each under the one form that reaches it (main's
        `_remote_paragraph`); "" while the relay roster is empty."""
        from hermes.tools.bots import relay

        me = self.member(self.me)
        rows = relay.roster(me.path) if me else []
        if not rows:
            return ""
        lines = [" — ".join(p for p in (f"- `@{form}`", f"on {row.connection_label or row.connection_id}", row.title,
                                        row.description) if p)
                 for row, form in zip(rows, relay.forms(rows, self.taken()), strict=True)]
        return ("\n\nTeammates on OTHER connected machines (reachable through the Desktop relay — message them with "
                "message_agent exactly like local teammates; replies arrive as completion notifications the same way, "
                "or via reply_delivery=\"poll\" as below):\n" + "\n".join(lines))

    def _peer_paragraph(self) -> str:
        peers = self.peers()
        if not peers:
            return ""
        listed = ", ".join(f"`{p}`" for p in peers)
        return (
            "\n\nTeammates on OTHER machines: this install also has peer gateways "
            f"registered ({listed}). Message an agent on a peer the same way — "
            'message_agent with target "<peer>/<agent-name>" (or "<peer>" alone '
            "for the peer's main agent). Run `hermes peer list` for the live "
            "peer list."
        )
