"""Start the gateway when a chat at this terminal needs one, by `main`'s rules.

`main`'s command line is a client of its gateway, so each chat surface (the REPL at start, `chat -q`, `-z`)
ensures one runs (`ensure_gateway_runtime`, `hermes_cli/gateway_runtime.py:472`). Here the chat runs in this
process; what still needs a gateway is the cron scheduler, which runs only inside one (2107ea5f90: it stays
up while an enabled job exists). So when the home holds a runnable cron job, the installed gateway service
is started (`hermes.gateway.start_if_installed`: never installs, never starts an unmanaged process), off the
caller's thread and silently, as `main` is silent there; what it would say goes to the log.
"""

import json
import logging
import threading
from collections.abc import Mapping

from hermes.core.home import Home
from hermes.core.layout import cron_jobs

log = logging.getLogger(__name__)


def wanted(home: Home) -> bool:
    """A runnable job is stored in `cron/jobs.json` (read only; a missing or unreadable file: no)."""
    from hermes.tools.scheduling.jobs import runnable

    try:
        data = json.loads(cron_jobs(home.path).read_bytes().decode("utf-8-sig"), strict=False)
    except (OSError, ValueError):
        return False
    records = data.get("jobs") if isinstance(data, dict) else data   # the shapes `hermes.tools.scheduling.jobs` reads
    if isinstance(records, dict):
        records = list(records.values())
    return isinstance(records, list) and any(isinstance(r, dict) and runnable(r) for r in records)


def ensure(home: Home, environ: Mapping[str, str]) -> None:
    """Start the profile's installed gateway if a cron job needs it; never raises, never prints."""
    try:
        if not wanted(home):
            return
        from hermes.gateway import start_if_installed

        started = start_if_installed(home, environ)
        log.info("gateway on demand for %s: %s %s", home.path, started.outcome, " / ".join(started.lines))
    except Exception:  # a convenience for cron: the chat goes on without it
        log.debug("gateway on demand failed", exc_info=True)


def ensure_behind(home: Home, environ: Mapping[str, str]) -> threading.Thread:
    """`ensure` on a daemon thread (the chat does not wait for a service manager)."""
    thread = threading.Thread(target=ensure, args=(home, environ), name="hermes-gateway-demand", daemon=True)
    thread.start()
    return thread
