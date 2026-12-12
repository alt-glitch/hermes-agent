"""Who may run which slash command in a chat: `main`'s per-platform admin gating (`gateway/slash_access.py`).

A second axis beside who may talk at all (`inbound.access`): of the people allowed to talk to the bot,
which may run which commands. Two lists per scope, written in the platform's block
(`telegram: {allow_admin_from: [...], user_allowed_commands: [...]}`, and `group_` forms for
groups): admins run everything; everyone else runs `/help`, `/whoami` and the commands listed.
No admin list for a scope leaves that scope ungated, so a home that never listed an admin behaves
as before. Plain chat is never gated. The policy is the receiving bot's profile's (its platform
block), so under one gateway for every profile a chat routed to another profile is still judged
by the bot that received it, as `main` decides (#121705).

Not here: WhatsApp's LID-to-phone matching of an admin (`main`'s `same_principal`); an admin
listed by phone number is matched by the id the platform sends only.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from hermes.core.i18n import Strings
from hermes.gateway.types import ChatType, Sender

ALWAYS_ALLOWED = frozenset({"help", "whoami"})
"""What every allowed person keeps under gating, so a non-admin can still learn what they may run."""

FOLDED_FORMS = {"goal-add": "/goal add|remove|subgoals", "model-runtime": "/model --runtime",
                "status-egress": "/status (egress)", "help-pages": "/help <page>"}
"""Permission keys that name a form of a command rather than the command (`main`'s
`FOLDED_PERMISSION_FORMS`), and how a denial or a list shows them."""

_RETIRED = {"subgoal": "goal-add", "codex-runtime": "model-runtime", "egress": "status-egress",
            "commands": "help-pages", "topup": "billing"}
_SCOPES = {"dm": ("allow_admin_from", "user_allowed_commands"),
           "group": ("group_allow_admin_from", "group_user_allowed_commands")}

ADMIN_ONLY = "⛔ /{command} is admin-only here. {suffix}"
_CAN_RUN = "You can run: "
_WHOAMI_HINT = ". Use /whoami for the full list."
_NONE = ("No slash commands are enabled for non-admins on this platform. Ask an admin to add you to "
         "allow_admin_from or to set user_allowed_commands.")


@dataclass(frozen=True, slots=True)
class Policy:
    """One platform's policy for one scope. `enabled` False: everyone runs everything."""

    enabled: bool
    admins: frozenset[str]
    commands: frozenset[str]

    @property
    def runnable(self) -> frozenset[str]:
        """What a non-admin may run beyond `ALWAYS_ALLOWED` (whoever may approve may also deny)."""
        return self.commands | {"deny"} if "approve" in self.commands else self.commands

    def is_admin(self, user: str | None) -> bool:
        return not self.enabled or (bool(user) and user in self.admins)

    def can_run(self, user: str | None, key: str) -> bool:
        return self.is_admin(user) or key in ALWAYS_ALLOWED or key in self.runnable


def _items(raw: object) -> Iterable[str]:
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple, set, frozenset)):
        return (str(item).strip() for item in raw)
    if isinstance(raw, str):
        return (part.strip() for part in raw.split(","))
    return (str(raw).strip(),)


def _ids(raw: object) -> frozenset[str]:
    return frozenset(item for item in _items(raw) if item)


def identities(sender: Sender | None) -> frozenset[str]:
    """Signal, among others, can identify the same person by two ids."""
    return frozenset(value for value in (sender.id, sender.id_alt) if value) if sender else frozenset()


@dataclass(frozen=True, slots=True)
class Approvals:
    """Who may answer a prompt in a chat shared by several admitted people."""

    approvers: frozenset[str] = frozenset({"*"})
    independent: bool = False

    @classmethod
    def parse(cls, config: Mapping[str, object]) -> Approvals:
        raw = config.get("approvers")
        return cls(_ids(["*"] if raw is None else raw), config.get("approvers_only") is True)

    def refusal(self, rule: Policy, sender: Sender, requester: Sender | None, command: str,
                labels: Strings) -> str | None:
        """An exec decision is approve or deny. A confirmation runs its original command.
        Clarify has no slash command. Only exec decisions support independent reviewers.
        """
        actor = identities(sender)
        wildcard = "*" in self.approvers
        reviewer = bool(actor & (rule.admins | self.approvers))
        if self.independent and command in ("approve", "deny"):
            if (actor and command == "deny") or (not wildcard and reviewer):
                return None
        elif wildcard and actor:
            if not command or any(rule.can_run(user, command) for user in actor):
                return None
            return labels("gateway.unauthorized.admin_only", command=command, suffix="").strip()
        elif reviewer or actor & identities(requester):
            return None
        elif requester and requester.id:
            return labels("gateway.exec_approval.not_requester", requester=requester.name or requester.id)
        return labels("gateway.exec_approval.not_requester_admins_only")


def _commands(raw: object) -> frozenset[str]:
    """`/help` or `help`, any case; a retired name grants what replaced it."""
    names = (item.lstrip("/").lower() for item in _items(raw))
    return frozenset(_RETIRED.get(name.replace("_", "-"), name) for name in names if name)


def _scope(extra: Mapping[str, object], scope: str) -> Policy:
    admin_key, command_key = _SCOPES[scope]
    admins = _ids(extra.get(admin_key))
    commands = _commands(extra.get(command_key))
    if scope == "dm" and not commands:   # a DM without its own list borrows the group's commands, never its admins
        commands = _commands(extra.get("group_user_allowed_commands"))
    return Policy(bool(admins), admins, commands)


def policy(extra: Mapping[str, object], chat_type: ChatType | None) -> Policy:
    """The policy of one platform block for a chat of *chat_type* (`main`'s `policy_for_chat_type`).
    No chat type: whichever scope is gated; both gated, only what both grant."""
    if chat_type is not None:
        return _scope(extra, "dm" if chat_type is ChatType.DM else "group")
    dm, group = _scope(extra, "dm"), _scope(extra, "group")
    if dm.enabled and group.enabled:
        return Policy(True, dm.admins & group.admins, dm.commands & group.commands)
    return dm if dm.enabled else group


def keys(command: str, args: str) -> tuple[str, ...]:
    """The permission keys any one of which admits `/<command> <args>`: a folded form needs its own
    key, not its parent's (`goal-add` runs `/goal add` but never sets the goal)."""
    first = args.strip().split(None, 1)[0].lower() if args.strip() else ""
    if command == "goal":
        return ("goal-add",) if first in ("add", "remove", "subgoals") else (command,)
    if command == "model":
        return ("model-runtime",) if first == "--runtime" else (command,)
    if command == "status":
        return ("status", "status-egress")
    return (command,)


def shown(key: str) -> str:
    return FOLDED_FORMS.get(key, f"/{key}")


def denial(rule: Policy, user: str | None, command: str, args: str) -> str | None:
    """`main`'s refusal when no key admits the command for *user*; None when it may run."""
    if not rule.enabled or any(rule.can_run(user, key) for key in keys(command, args)):
        return None
    preview = sorted(rule.runnable)
    suffix = (_CAN_RUN + ", ".join(map(shown, preview[:12])) + ("…" if len(preview) > 12 else "") + _WHOAMI_HINT
              if preview else _NONE)
    return ADMIN_ONLY.format(command=shown(keys(command, args)[0]).lstrip("/"), suffix=suffix)
