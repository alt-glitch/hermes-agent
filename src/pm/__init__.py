"""pm: Hermes's own runtime and package manager. Standard library only; imports nothing from
`hermes`, because it runs before Hermes's environment exists.

Modules:
    cli          `hermes pm ...`: the parser and the per-command handlers
    _api         extras, tools and side environments for the rest of Hermes
    _commands    install, status, env, doctor, repair, gc, environment
    _upstream    lock (relock uv.lock, --bump) and update, with the release-age rule
    _bundle      bundle: a relocatable payload for the desktop and image builds
    _boot        the launcher's first step: select, lease, run Hermes
    _install     the install session: tools and the app venv, converging from the records
    _collect     gc: one pass, one rule per kind of thing pm keeps
    _migrate     taking over what `main`'s pm left on disk
    _store       the tool store: immutable entries, store.json, one lock
    _generation  Family and Generation: every environment pm builds and switches
    _state       one checkout's install state and the user's intent
    _venv        Python environment inputs and builds
    _lockfile    pm/lock.json
    _packages    the tool table
    _project     pyproject.toml extras, gates and PEP 508 markers
    _receipt     receipts for `pm status`
    _ledger      restart obligations
    _download    verified, resumable downloads
    _archive     contained unpacking
    _lease       Lease: a kernel lock with a holder record and a fencing token
    _proc        ProcessId
    _target      Target and host detection
    _version     Version: one order for every tool version
    _layout      where everything is
    _fs          the only module that writes, renames, removes or locks
    _errors      InstallError
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pm._api import Extras as Extras
    from pm._api import ensure_tool as ensure_tool
    from pm._api import environment_python as environment_python
    from pm._api import find_tool as find_tool
    from pm._api import lazy_installs_allowed as lazy_installs_allowed
    from pm._api import tool_env as tool_env
    from pm._errors import InstallError as InstallError
    from pm._install import Tool as Tool
    from pm._layout import Layout as Layout
    from pm._ledger import ObligationLedger as ObligationLedger
    from pm._proc import ProcessId as ProcessId
    from pm._target import Target as Target
    from pm._version import Version as Version

# Resolved on first use, so `hermes pm status` pays for the modules it reads and no others.
_HOME = {
    "Extras": "pm._api", "ensure_tool": "pm._api", "environment_python": "pm._api", "find_tool": "pm._api",
    "lazy_installs_allowed": "pm._api", "tool_env": "pm._api", "InstallError": "pm._errors",
    "Tool": "pm._install", "Layout": "pm._layout", "ObligationLedger": "pm._ledger", "ProcessId": "pm._proc",
    "Target": "pm._target", "Version": "pm._version",
}

__all__ = sorted(_HOME)


def __getattr__(name: str) -> Any:
    module = _HOME.get(name)
    if module is None:
        raise AttributeError(f"module 'pm' has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(module), name)
