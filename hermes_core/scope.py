"""Who an activity serves: `(tenant, agent, actor)`, the agent's owner, and the turn's lease.

Every activity a gateway runs for a profile binds a `Scope` (with `hermes_core.home.push`): a turn,
cache eviction, a cron tick, a notifier, a deferred callback. A turn binds a `TurnScope`, which
adds the session, the turn and the turn's `Fence`. The actor is always present: the person a turn
serves, or a `System` reason for work no person started. Every scope also names the agent's owner
(one `Principal` for a personal agent, one `Group` for a shared one) and whether the activity may
administer the agent. On a local install the tenant is `LOCAL_TENANT`, the agent is the profile
home path, the actor and owner are `LOCAL_OWNER`, and it may administer.

Values only: the context-local slot they are bound in, together with the home, the secret mapping
and the terminal policy, is `hermes_core.home.Binding`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import NamedTuple, cast

LOCAL_TENANT = "local"


@dataclass(frozen=True)
class Principal:
    """A person: the member of a tenant an activity acts for."""

    id: str

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Principal.id must be a non-empty string")


@dataclass(frozen=True)
class System:
    """Work no person started (boot probes, config reloads): names why it runs."""

    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or not self.reason:
            raise ValueError("System.reason must be a non-empty string")


@dataclass(frozen=True)
class Group:
    """A set of a tenant's principals that owns shared agents. Membership lives with the identity
    provider, not here: a scope carries only what the signed claim granted."""

    id: str

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Group.id must be a non-empty string")


Actor = Principal | System
Owner = Principal | Group

# The single user of a local install. Local installs have one person, so every local activity
# acts for them; a shared deployment resolves the actor from the signed inbound frame instead.
LOCAL_OWNER = Principal("owner")


def _positive_int(value: object, what: str) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(f"{what} must be a positive int")


@dataclass(frozen=True)
class Fence:
    """The lease a turn runs under: the owner epoch of the replica that claimed it and the
    session's runtime generation at the claim. A store checks it against the session's current
    lease on every write the turn makes, so a superseded owner's late write is rejected."""

    epoch: int
    generation: int

    def __post_init__(self) -> None:
        _positive_int(self.epoch, "Fence.epoch")
        _positive_int(self.generation, "Fence.generation")


_UNSET_OWNER: Owner = cast(Owner, None)
_UNSET_ADMIN: bool = cast(bool, None)


@dataclass(frozen=True)
class Scope:
    """Who an activity serves: ``(tenant, agent, actor)``, plus the agent's owner and whether the
    activity may administer the agent (its keys, settings, plugins, cron, deletion). Any turn,
    administering or not, still updates the agent's memory and skills.

    ``owner`` and ``can_administer`` are keyword-only. A local scope may omit them: the owner is
    the local person (the actor when it is a person, else :data:`LOCAL_OWNER`) and it may
    administer. A hosted scope must name both, as its identity verifier read them from a signed
    claim; who administers is decided there (in Hermes Cloud: a personal agent's owner, and the
    org's owners and admins for an agent owned by the org or a group), never here."""

    tenant: str
    agent: str
    actor: Actor
    owner: Owner = field(default=_UNSET_OWNER, kw_only=True)
    can_administer: bool = field(default=_UNSET_ADMIN, kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.tenant, str) or not self.tenant:
            raise ValueError("Scope.tenant must be a non-empty string")
        if not isinstance(self.agent, str) or not self.agent:
            raise ValueError("Scope.agent must be a non-empty string")
        if not isinstance(self.actor, (Principal, System)):
            raise TypeError("Scope.actor must be a Principal or a System")
        if self.owner is None or self.can_administer is None:
            if not self.is_local:
                raise ValueError("a hosted Scope must name its owner and whether it may administer")
            if self.owner is None:
                object.__setattr__(self, "owner", self.actor if isinstance(self.actor, Principal) else LOCAL_OWNER)
            if self.can_administer is None:
                object.__setattr__(self, "can_administer", True)
        if not isinstance(self.owner, (Principal, Group)):
            raise TypeError("Scope.owner must be a Principal or a Group")
        if type(self.can_administer) is not bool:
            raise TypeError("Scope.can_administer must be a bool")

    @property
    def is_local(self) -> bool:
        return self.tenant == LOCAL_TENANT

    def home(self) -> str | None:
        """The profile home this scope's state lives in: the agent path on a local install.

        ``None`` for a hosted scope, whose state lives behind the storage ports rather than in a
        directory."""
        return self.agent if self.is_local else None

    def for_turn(self, session: str, turn: str, fence: Fence) -> TurnScope:
        """This scope as one turn of *session*, run under *fence*."""
        return TurnScope(self.tenant, self.agent, self.actor, session, turn, fence,
                         owner=self.owner, can_administer=self.can_administer)


@dataclass(frozen=True)
class TurnScope(Scope):
    """A :class:`Scope` for one turn: adds the session the turn belongs to, the turn id and the
    :class:`Fence` it was claimed under."""

    session: str
    turn: str
    fence: Fence

    def __post_init__(self) -> None:
        Scope.__post_init__(self)
        if not isinstance(self.session, str) or not self.session:
            raise ValueError("TurnScope.session must be a non-empty string")
        if not isinstance(self.turn, str) or not self.turn:
            raise ValueError("TurnScope.turn must be a non-empty string")
        if not isinstance(self.fence, Fence):
            raise TypeError("TurnScope.fence must be a Fence")

    def for_turn(self, session: str, turn: str, fence: Fence) -> TurnScope:
        return replace(self, session=session, turn=turn, fence=fence)


class ScopeSwitchRefused(RuntimeError):
    """A change that would split the bound scope, or move a hosted one.

    A hosted activity's agent comes from the signed inbound frame; switching to another profile
    mid-activity would serve one agent's work with another's state. Inside any bound scope,
    clearing one piece (secrets, terminal policy) would leave the others describing a profile it
    no longer matches. Bind a new scope at the activity's entry point instead
    (``agent.runtime_scope.bind_profile_scope``)."""


class BoundSecrets(NamedTuple):
    """An installed secret mapping plus the home it was built for, when the binder declared one:
    the provenance ``serves_routed_profile`` needs when a binding skips the home override."""

    mapping: Mapping[str, str]
    profile_home: str | None
