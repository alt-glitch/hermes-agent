"""The approval settings one call is judged under, parsed once from config, environment and the
conversation (`Policy.read`). Nothing else in the gate reads config or the environment."""
from __future__ import annotations

import enum
import functools
import sys
import textwrap
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool, parse_int

if TYPE_CHECKING:
    from hermes.core.config.store import Config

# The longest wait a platform timer accepts without overflowing (about a year, as main clamps).
MAX_TIMEOUT_S = 365 * 24 * 3600
UNATTENDED_PLATFORMS = frozenset({"webhook", "msgraph_webhook", "api_server"})
_APPROVE_WORDS = frozenset({"approve", "off", "allow", "yes"})


class Mode(enum.StrEnum):
    MANUAL = "manual"
    SMART = "smart"
    OFF = "off"


def parse_mode(value: Any) -> Mode:
    """`approvals.mode`; YAML reads a bare `off` as False. Anything unknown is manual."""
    if isinstance(value, bool):
        return Mode.OFF if value is False else Mode.MANUAL
    if isinstance(value, str) and value.strip().lower() in Mode.__members__.values():
        return Mode(value.strip().lower())
    return Mode.MANUAL


@dataclass(frozen=True, slots=True)
class Unattended:
    """A context with nobody to answer a prompt, and what its `approvals.<key>` setting says."""

    name: str              # single_query | cron | unattended
    key: str               # approvals.<key>
    clause: str            # why nobody can approve
    scope: str             # completes "To allow dangerous commands ..."
    trust: str             # execute_code: "approve only if ..."
    approve: bool          # approvals.<key> says approve

    def block_message(self, subject: str, *, noun: str = "dangerous commands",
                      advice: str = "Find an alternative approach that avoids this command.") -> str:
        return (f"BLOCKED: {subject} but {self.clause}. {advice} To allow {noun} {self.scope}, set "
                f"approvals.{self.key}: approve in config.yaml.")


@dataclass(frozen=True, slots=True)
class Policy:
    """Everything `decide` needs besides the command and the grants."""

    mode: Mode = Mode.MANUAL
    timeout: int = 300
    deny: tuple[str, ...] = ()                 # approvals.deny globs
    allowlist: frozenset[str] = frozenset()    # command_allowlist (keys, command texts, globs)
    yolo: bool = False                         # --yolo, HERMES_YOLO_MODE or /yolo
    sudo_password: bool = False                # SUDO_PASSWORD is set: `sudo -S` is the user's own setup
    human: bool = False                        # a person can answer a prompt now
    unattended: tuple[Unattended, ...] = ()    # active contexts with nobody to answer
    smart_policy: str = ""
    breaker: int = 3                           # consecutive guardian denials before the hard stop
    protected: tuple[str, ...] = ()            # Hermes's own runtime: deleting it is a floor

    @classmethod
    def read(cls, config: Config, environ: Mapping[str, str], *, platform: str, oneshot: bool,
             yolo: bool = False, human: bool = False) -> Policy:
        approvals = config.get("approvals") or {}
        if not isinstance(approvals, Mapping):
            approvals = {}
        timeout = parse_int(approvals.get("timeout"), 300)
        return cls(
            mode=parse_mode(approvals.get("mode", "manual")),
            timeout=min(max(timeout, 0), MAX_TIMEOUT_S),
            deny=tuple(g.strip() for g in approvals.get("deny") or () if isinstance(g, str) and g.strip()),
            allowlist=read_allowlist(config.get("command_allowlist")),
            yolo=yolo or parse_bool(environ.get("HERMES_YOLO_MODE"), False),
            sudo_password=bool(environ.get("SUDO_PASSWORD")),
            human=human,
            unattended=_contexts(approvals, platform=platform, oneshot=oneshot),
            smart_policy=str(approvals.get("smart_policy") or "").strip(),
            breaker=parse_int(approvals.get("denial_breaker_threshold"), 3),
            protected=runtime_paths(),
        )


def read_allowlist(raw: Any) -> frozenset[str]:
    """`command_allowlist` as a set of strings. A legacy scalar YAML string holding a list is
    recovered; anything else malformed counts as empty (as main reads it)."""
    if isinstance(raw, str):
        from hermes.core.config.yaml import YamlError, parse

        try:
            raw = parse("v:\n" + textwrap.indent(raw, "  ")).get("v")
        except YamlError:
            return frozenset()
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        return frozenset()
    return frozenset(raw)


def _contexts(approvals: Mapping[str, Any], *, platform: str, oneshot: bool) -> tuple[Unattended, ...]:
    """Active unattended contexts, single-query first; cron beats an unattended platform."""
    def approve(key: str) -> bool:
        return str(approvals.get(key, "deny")).strip().lower() in _APPROVE_WORDS

    found: list[Unattended] = []
    if oneshot:
        found.append(Unattended("single_query", "single_query_mode",
                                "single-query mode (-q) runs without a user present to approve it",
                                "in single-query mode", "this single-query run is intentionally trusted",
                                approve("single_query_mode")))
    if platform == "cron":
        found.append(Unattended("cron", "cron_mode", "cron jobs run without a user present to approve it",
                                "in cron jobs", "this cron profile is intentionally trusted", approve("cron_mode")))
    elif platform in UNATTENDED_PLATFORMS:
        found.append(Unattended(
            "unattended", "unattended_mode",
            f"this session runs on an unattended platform ({platform}) with no user present to approve it",
            "on unattended platforms", "sessions on this surface are intentionally trusted",
            approve("unattended_mode")))
    return tuple(found)


@functools.cache
def runtime_paths() -> tuple[str, ...]:
    """The interpreter and environment this process runs from: deleting them breaks the next start."""
    paths = {sys.prefix, sys.executable, getattr(sys, "_base_executable", "") or ""}
    cfg = Path(sys.prefix, "pyvenv.cfg")
    try:
        for line in cfg.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "home" and value.strip():
                paths.add(value.strip())
    except OSError:
        pass
    return tuple(sorted(p for p in paths if p))
