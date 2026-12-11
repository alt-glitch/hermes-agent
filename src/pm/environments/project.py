"""The checkout's `pyproject.toml` as pm needs it: extras, their platform gates, their anchors.

    [project.optional-dependencies]       extras; `hermes-agent[a,b]` inside one is expanded
    [tool.hermes] opt-in-extras            extras the default `[all]` selection leaves out
    [tool.hermes.extras-platforms]         extra -> PEP 508 marker: where it can be installed
    [tool.hermes.extras-anchors]           extra -> module(s) whose import proves it installed

Every name is held in PEP 503 normal form (PM-10). PEP 508 markers are evaluated by a small
evaluator of their grammar (pm imports no `packaging`).
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pm.environments.state import normalize
from pm.artifacts.version import Version

_REQUIREMENT_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[([^\]]*)\])?")


@dataclass(frozen=True, slots=True)
class Project:
    name: str
    extras: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # normalized -> requirements
    opt_in: frozenset[str] = frozenset()
    gates: Mapping[str, str] = field(default_factory=dict)
    anchors: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def load(cls, checkout: Path) -> Project:
        with (checkout / "pyproject.toml").open("rb") as handle:
            return cls.parse(tomllib.load(handle))

    @classmethod
    def parse(cls, data: Mapping[str, Any]) -> Project:
        project = data.get("project", {})
        hermes = data.get("tool", {}).get("hermes", {})
        raw_extras = project.get("optional-dependencies", {}) or {}
        anchors = {}
        for extra, modules in (hermes.get("extras-anchors", {}) or {}).items():
            anchors[normalize(extra)] = (modules,) if isinstance(modules, str) else tuple(modules)
        return cls(normalize(project.get("name", "")),
                   {normalize(k): tuple(v) for k, v in raw_extras.items()},
                   frozenset(normalize(n) for n in hermes.get("opt-in-extras", [])),
                   {normalize(k): str(v) for k, v in (hermes.get("extras-platforms", {}) or {}).items()},
                   anchors)

    def expand(self, extras: frozenset[str]) -> tuple[frozenset[str], tuple[str, ...]]:
        """(every extra reached through self-references, the third-party requirements)."""
        seen: set[str] = set()
        requirements: list[str] = []
        pending = [normalize(e) for e in extras]
        while pending:
            extra = pending.pop()
            if extra in seen or extra not in self.extras:
                continue
            seen.add(extra)
            for requirement in self.extras[extra]:
                match = _REQUIREMENT_NAME.match(requirement)
                if match and normalize(match[1]) == self.name:
                    pending.extend(normalize(e) for e in (match[2] or "").split(",") if e.strip())
                else:
                    requirements.append(requirement)
        return frozenset(seen), tuple(requirements)

    def default_selection(self, added: frozenset[str], removed: frozenset[str]) -> frozenset[str]:
        """What a sync installs: [all] plus what the user added, minus what they removed, of what
        this checkout declares and this platform supports."""
        wanted = ({"all"} | added) - removed
        return frozenset(e for e in wanted if e in self.extras and self.supported(e))

    def droppable(self) -> frozenset[str]:
        """Extras outside the [all] closure (`--without` accepts these)."""
        inside, _ = self.expand(frozenset({"all"}))
        return frozenset(self.extras) - inside

    def supported(self, extra: str, environment: Mapping[str, str] | None = None) -> bool:
        marker = self.gates.get(normalize(extra))
        if marker is None:
            return True
        try:
            return evaluate_marker(marker, environment or marker_environment())
        except ValueError:
            return True  # a malformed gate must not make an extra uninstallable; the resolver decides

    def anchors_of(self, extra: str) -> tuple[str, ...]:
        name = normalize(extra)
        return self.anchors.get(name, (name.replace("-", "_"),))


def marker_environment() -> dict[str, str]:
    import platform

    return {"sys_platform": sys.platform, "platform_system": platform.system(),
            "platform_machine": platform.machine(), "os_name": os.name,
            "python_version": ".".join(platform.python_version_tuple()[:2]),
            "python_full_version": platform.python_version(),
            "implementation_name": sys.implementation.name, "platform_release": platform.release()}


_TOKEN = re.compile(r"\s*(\(|\)|==|!=|~=|<=|>=|<|>|not\s+in\b|in\b|and\b|or\b|'[^']*'|\"[^\"]*\"|[A-Za-z_.]+)")
_VERSION_KEYS = frozenset({"python_version", "python_full_version", "platform_release"})


def evaluate_marker(marker: str, environment: Mapping[str, str]) -> bool:
    tokens, position = [], 0
    while position < len(marker.rstrip()):
        match = _TOKEN.match(marker, position)
        if match is None:
            raise ValueError(f"cannot read marker at {marker[position:]!r}")
        tokens.append(re.sub(r"\s+", " ", match[1]))
        position = match.end()
    value, rest = _or(tokens, environment)
    if rest:
        raise ValueError(f"trailing tokens in marker: {rest}")
    return value


def _or(tokens: list[str], env: Mapping[str, str]) -> tuple[bool, list[str]]:
    value, tokens = _and(tokens, env)
    while tokens and tokens[0] == "or":
        right, tokens = _and(tokens[1:], env)
        value = value or right
    return value, tokens


def _and(tokens: list[str], env: Mapping[str, str]) -> tuple[bool, list[str]]:
    value, tokens = _atom(tokens, env)
    while tokens and tokens[0] == "and":
        right, tokens = _atom(tokens[1:], env)
        value = value and right
    return value, tokens


def _atom(tokens: list[str], env: Mapping[str, str]) -> tuple[bool, list[str]]:
    if tokens and tokens[0] == "(":
        value, tokens = _or(tokens[1:], env)
        if not tokens or tokens[0] != ")":
            raise ValueError("unbalanced parenthesis in marker")
        return value, tokens[1:]
    if len(tokens) < 3:
        raise ValueError("incomplete marker comparison")
    left, op, right = tokens[:3]
    versions = left in _VERSION_KEYS or right in _VERSION_KEYS
    return _compare(_operand(left, env), op, _operand(right, env), versions), tokens[3:]


def _operand(token: str, env: Mapping[str, str]) -> str:
    if token[:1] in "'\"":
        return token[1:-1]
    if token not in env:
        raise ValueError(f"unknown marker variable {token!r}")
    return env[token]


def _compare(left: str, op: str, right: str, versions: bool) -> bool:
    if op in ("in", "not in"):
        return (left in right) == (op == "in")
    if versions and op != "~=":
        try:
            a, b = Version.parse(left), Version.parse(right)
            return {"==": a.key == b.key, "!=": a.key != b.key, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
        except ValueError:
            pass
    return {"==": left == right, "!=": left != right, "<": left < right, "<=": left <= right,
            ">": left > right, ">=": left >= right, "~=": left.startswith(right.rsplit(".", 1)[0])}[op]
