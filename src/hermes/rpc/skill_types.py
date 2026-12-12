"""Skill Hub offers, separate from the skills a profile can already invoke."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillOffer:
    identifier: str
    name: str
    description: str
    category: str
    upstream: str
    installed: bool
    source: str = "official"


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillOffers:
    skills: tuple[SkillOffer, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchSkills:
    query: str
    source: str = "all"
    page: int = 1
    limit: int = 25


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillMatches:
    skills: tuple[SkillOffer, ...]
    stale: bool
    more: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class PreviewSkill:
    identifier: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillPreview:
    identifier: str
    name: str
    files: tuple[str, ...]
    content: str
    revision: str
    verdict: str
    trust: str
    findings: tuple[str, ...]
    upstream: str


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallSkill:
    identifier: str
    revision: str
    category: str = ""
    force: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class UninstallSkill:
    name: str
    revision: str
    """The revision of the installed document. Removed packages are kept under skills/.hub."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillUpdate:
    name: str
    identifier: str
    status: str
    modified: bool
    revision: str
    verdict: str
    trust: str
    findings: tuple[str, ...]
    error: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillUpdates:
    skills: tuple[SkillUpdate, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateSkill:
    name: str
    revision: str
    overwrite: bool = False
    """Replace edited files only with explicit consent. Scan checks always apply."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillUpdated:
    backup: str
