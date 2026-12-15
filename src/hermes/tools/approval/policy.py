"""The approval settings one call is judged under, parsed once from config, environment and the
conversation (`Policy.read`). Nothing else in the gate reads config or the environment."""

import enum
import functools
import os
import re
import sys
import textwrap
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool, parse_int
from hermes.tools.approval.detect import Context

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



def timeout_of(approvals: Mapping[str, object]) -> int:
    """The `approvals` section's `timeout`: how long a person's approval is waited for, in seconds (300 unless
    set; clamped to a year)."""
    return min(max(parse_int(approvals.get("timeout"), 300), 0), MAX_TIMEOUT_S)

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
    stranded: bool = False                     # a delegated child nobody can be asked for (no context either)
    smart_policy: str = ""
    breaker: int = 3                           # consecutive guardian denials before the hard stop
    protected: tuple[tuple[str, str], ...] = ()  # Hermes's own runtime (path, label): deleting it is a floor
    context: Context = field(default_factory=Context)  # home, Hermes home and cwd the shell sees
    deny_readable: bool = True

    @classmethod
    def read(cls, config: Config, environ: Mapping[str, str], *, platform: str, oneshot: bool,
             yolo: bool = False, human: bool = False, hermes_home: str = "", cwd: str = "",
             delegated: bool = False) -> Policy:
        raw = config.get("approvals", {})
        approvals = raw if isinstance(raw, Mapping) else {}
        deny = approvals.get("deny", ())
        if deny is None:
            deny = ()
        readable = (isinstance(raw, Mapping) and isinstance(deny, (list, tuple))
                    and all(isinstance(g, str) for g in deny))
        return cls(
            mode=parse_mode(approvals.get("mode", "manual")),
            timeout=timeout_of(approvals),
            deny=tuple(g.strip() for g in deny if g.strip()) if readable else (),
            deny_readable=readable,
            allowlist=read_allowlist(config.get("command_allowlist")),
            yolo=yolo or parse_bool(environ.get("HERMES_YOLO_MODE"), False),
            sudo_password=bool(environ.get("SUDO_PASSWORD")),
            human=human,
            unattended=(contexts := _contexts(approvals, platform=platform, oneshot=oneshot)),
            stranded=delegated and not human and not contexts,
            smart_policy=str(approvals.get("smart_policy") or "").strip(),
            breaker=parse_int(approvals.get("denial_breaker_threshold"), 3),
            protected=runtime_paths(),
            context=Context(home=environ.get("HOME", ""), hermes_home=hermes_home, cwd=cwd),
        )


def read_timeout(config: Config) -> int:
    """`approvals.timeout`: seconds a prompt waits for its answer (300 when unset or unreadable), clamped to what a
    platform timer accepts (`main` clamps at the config read, #83220)."""
    raw = config.get("approvals", {})
    return timeout_of(raw if isinstance(raw, Mapping) else {})


def read_allowlist(raw: object) -> frozenset[str]:
    """`command_allowlist` as a set of strings. A legacy scalar YAML string holding a list is
    recovered; anything else malformed counts as empty (as main reads it)."""
    return parse_allowlist(raw) or frozenset()


def parse_allowlist(raw: object) -> frozenset[str] | None:
    """Keep invalid data distinct from an empty list for callers about to write the key."""
    if isinstance(raw, str):
        from hermes.core.config.yaml import YamlError, parse

        try:
            raw = parse("v:\n" + textwrap.indent(raw, "  ")).get("v")
        except YamlError:
            return None
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        return None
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


# A uv-managed interpreter lives under `.../python/cpython-<version>[-<platform>]/...`.
_UV_PYTHON_RE = re.compile(r"(?i)(?P<root>.*[/\\]python[/\\]cpython-(?P<version>\d+(?:\.\d+)*)(?:[-_][^/\\]*)?)"
                           r"(?:[/\\].*)?$")


@functools.cache
def runtime_paths() -> tuple[tuple[str, str], ...]:
    """The interpreter and environment this process runs from, each with main's label: deleting
    them breaks the next start before any tool can run."""
    exe, prefix = os.path.realpath(sys.executable or ""), os.path.realpath(sys.prefix or "")
    found: list[tuple[str, str]] = [(exe, "the Python interpreter this Hermes runtime is running from")]
    if prefix != exe:
        found.append((prefix, "this Hermes runtime's own virtualenv"))
    base = _venv_home(prefix) or getattr(sys, "_base_executable", "") or ""
    if base:
        base = os.path.realpath(base)
        found.append((base, "the base interpreter this Hermes venv depends on"))
        if match := _UV_PYTHON_RE.match(base):
            found.append((match["root"], "the uv-managed Python install this Hermes venv depends on "
                                         f"({match['version']})"))
    return tuple((path, label) for path, label in found if path and path != "/")


def _venv_home(prefix: str) -> str:
    try:
        for line in Path(prefix, "pyvenv.cfg").read_text(encoding="utf-8-sig", errors="replace").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "home" and value.strip():
                return value.strip()
    except OSError:
        pass
    return ""
