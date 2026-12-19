"""The terminal UI's slash table on a real server for a home: the host a `commands.run` from the terminal UI or
the desktop gets (`rpc.handlers.slash.RpcHost`, with the server's services), for tests that dispatch a line as it
does. The classic prompt's table these tests used went with the prompt (SPEC W3)."""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE, RpcHost
from hermes.rpc.types import SessionId

__all__ = ["TABLE", "terminal_host"]


@contextmanager
def terminal_host(home: Path, session: str | None = "s1", environ: Mapping[str, str] | None = None,
                  ) -> Generator[RpcHost]:
    """A server started on *home* and the terminal UI's host for *session* on it; the server stops after."""
    app = assembly.start(Home.at(home))
    try:
        yield RpcHost(app.services, SessionId(session) if session else None,
                      environ if environ is not None else {"HOME": str(home.parent)}, {},
                      Strings.for_profile(home, {}, dict(environ or {})))
    finally:
        app.close()
