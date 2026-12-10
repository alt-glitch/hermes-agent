"""Facade over `hermes_core.scope` (the scope values) and `hermes_core.home` (the one context-local
binding of scope, home, secrets and terminal policy), kept for code not yet moved to them.

The binding stores the home as a `hermes_core.home.Home`; this facade's `ScopeState` shows it as
the path string earlier readers expect, and `push_state(home=...)` accepts a string or a `Home`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from hermes_core import home as _home
from hermes_core.scope import (LOCAL_OWNER, LOCAL_TENANT, Actor, BoundSecrets, Fence, Group, Owner, Principal, Scope,
                               ScopeSwitchRefused, System, TurnScope)

__all__ = ["LOCAL_OWNER", "LOCAL_TENANT", "Actor", "BoundSecrets", "Fence", "Group", "Owner", "Principal", "Scope",
           "ScopeState", "ScopeSwitchRefused", "StateToken", "System", "TurnScope", "current_scope", "current_state",
           "pop_state", "push_state"]

StateToken = _home.BindToken
_STATE = _home._STATE


@dataclass(frozen=True)
class ScopeState:
    """`hermes_core.home.Binding` with the home as its path string (None: the process home)."""

    scope: Scope | None = None
    home: str | None = None
    secrets: BoundSecrets | None = None
    terminal: Any = None


def current_state() -> ScopeState:
    bound = _home.binding()
    return ScopeState(bound.scope, None if bound.home is None else str(bound.home.path), bound.secrets,
                      bound.terminal)


def current_scope() -> Scope | None:
    """The bound scope, or ``None`` outside any scoped activity."""
    return _home.binding().scope


def push_state(**fields: Any) -> StateToken:
    """Install the current state with *fields* (of `ScopeState`) changed."""
    if "home" in fields:
        home = fields["home"]
        fields["home"] = home if home is None or isinstance(home, _home.Home) else (
            _home.Home.at(os.fspath(home)) if os.fspath(home) else None)
    return _home.push(**fields)


def pop_state(token: StateToken) -> None:
    """Remove *token*'s change from this context's state (`hermes_core.home.pop`)."""
    _home.pop(token)
