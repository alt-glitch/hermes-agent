"""A transcript link identifies a pull request or issue. It cannot select the upstream host."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class LinkRef:
    provider: Literal["github", "linear"]
    scope: str
    """Repository owner/name for GitHub or workspace URL key for Linear."""
    identifier: str
    """Pull request number or issue key."""

    def canonical(self) -> LinkRef:
        if self.provider == "github":
            owner, _, repo = self.scope.partition("/")
            valid = (re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}", owner)
                     and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", repo) and repo not in {".", ".."}
                     and re.fullmatch(r"[1-9][0-9]{0,9}", self.identifier) and int(self.identifier) < 2**31)
        else:
            valid = (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", self.scope)
                     and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,9}-[1-9][0-9]{0,9}", self.identifier))
        if not valid:
            raise ValueError("Invalid pull request or issue reference.")
        return LinkRef(provider=self.provider, scope=self.scope.lower(), identifier=self.identifier.upper())


@dataclass(frozen=True, slots=True, kw_only=True)
class LinkPreview:
    title: str
    state: str
    excerpt: str
    updated_at: str
    person: str
    """PR author or issue assignee."""
    private: bool = False
    base: str = ""
    head: str = ""
    additions: int | None = None
    deletions: int | None = None
    changed_files: int | None = None
    state_name: str = ""
    color: str = ""
    priority: str = ""
    team: str = ""
    project: str = ""
    labels: Mapping[str, str] = field(default_factory=dict)
