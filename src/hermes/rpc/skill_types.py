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


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillOffers:
    skills: tuple[SkillOffer, ...]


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
    findings: tuple[str, ...]
    upstream: str


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallSkill:
    identifier: str
    revision: str
    category: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class UninstallSkill:
    name: str
    revision: str
    """The revision of the installed document. Removed packages are kept under skills/.hub."""
