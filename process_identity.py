"""Process identity of `pid=<n>[:pidns=<id>]` lock and lease holders, for the stores that still
write holder strings. Identity itself lives in `hermes_core.proc`; this module keeps the
namespace policy those strings need.

A `pid=<n>` holder is relative to its writer's PID namespace: a reader in a sibling namespace
(two containers on one volume, systemd `PrivatePIDs=`) sees a live holder as absent. Holders
are stamped with `pidns=<inode>` and a foreign stamp is never probed. Unstamped records differ
by policy:

- `holder_pid_checkable`: STRICT, for TTL rows (compression locks, turn leases). Unstamped
  defers to its expiry (a false defer self-heals within the TTL, a false reclaim ends a live turn).
- `persistent_record_pidns_checkable`: LEGACY, for no-expiry flock records. Unstamped keeps
  probing, or orphaned-lock cleanup could never run.

Platforms without PID namespaces (macOS, Windows) probe every pid; a failed Linux namespace
lookup makes every holder unverifiable. The Python option tables say which interpreter options
take a separate operand when an argv is read for the program it runs.
"""

from __future__ import annotations

import os
import re
import sys

from hermes_core import proc

_PYTHON_SHORT_OPTIONS_WITH_OPERANDS = frozenset({"Q", "W", "X"})
_PYTHON_LONG_OPTIONS_WITH_OPERANDS = frozenset({"--check-hash-based-pycs", "--jit"})

_PID_TOKEN_RE = re.compile(r"(?:^|:)pid=(\d+)(?::|$)")
_PIDNS_TOKEN_RE = re.compile(r"(?:^|:)pidns=(\d+)(?::|$)")


def pid_namespace_id() -> str | None:
    """What a holder records: its PID namespace inode on Linux; None where there is none or the
    lookup failed (a holder never asserts a namespace it cannot prove)."""
    return proc.pid_namespace()


def holder_namespace_token() -> str:
    """The `:pidns=<id>` fragment for a new holder string, or `""`:
    `f"pid={os.getpid()}{holder_namespace_token()}:turn=..."`."""
    ns = proc.pid_namespace()
    return f":pidns={ns}" if ns else ""


def _qualify(recorded: str | None, *, unstamped_checkable: bool) -> bool:
    if not sys.platform.startswith("linux"):
        return True  # one namespace: a pid is evidence on its own
    if recorded is None:
        return unstamped_checkable
    local = proc.pid_namespace()
    return local is not None and recorded == local  # our own lookup failed: no authority


def holder_pid_checkable(holder: str) -> bool:
    """STRICT: may a holder string's `pid=` be probed here? Foreign or unstamped: no."""
    match = _PIDNS_TOKEN_RE.search(holder or "")
    return _qualify(match.group(1) if match else None, unstamped_checkable=False)


def persistent_record_pidns_checkable(recorded: str | None) -> bool:
    """LEGACY: may a no-expiry record stamped *recorded* (None: unstamped) be probed here?"""
    return _qualify(recorded, unstamped_checkable=True)


def holder_process_is_dead(holder: str) -> bool:
    """True only when a `pid=<n>` holder's process is provably gone (no such process, or a
    zombie). Our own pid, a holder without a pid, a foreign or unstamped namespace and any doubt
    keep the lease until its TTL: a pid with no start time can be reused, so "alive" is never
    proof, only "gone" is."""
    match = _PID_TOKEN_RE.search(holder or "")
    pid = int(match.group(1)) if match else 0
    if not 0 < pid < 2**31 or pid == os.getpid() or not holder_pid_checkable(holder):
        return False
    return proc.ProcessId.read(pid) is None
