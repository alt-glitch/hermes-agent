"""A profile may move, be replaced at the same name, or hand off during MCP's long waits."""

import os
from pathlib import Path

from hermes.core.profiles.ownership import marker


class Owner:
    """Keep the directory which authorized the operation, including across delayed replies."""

    def __init__(self, home: Path) -> None:
        self.home = home
        try:
            self._opened = home.stat()
        except OSError:
            self._opened = None

    def problem(self) -> str | None:
        if claimed := marker(self.home):
            return claimed.message()
        try:
            if self._opened and os.path.samestat(self._opened, self.home.stat()):
                return None
        except OSError:
            pass
        return "The MCP profile folder changed. Reopen the profile and try again."

    def check(self) -> None:
        if reason := self.problem():
            raise ValueError(reason)
