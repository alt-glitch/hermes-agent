"""The plugin API's own version, and the one rule for whether a host can load a plugin.

A plugin declares the API it was written against (`api = 1`, or `api = "1.2"` when it uses something
added in 1.2). Within one major version the API only grows: new contribution kinds, new optional
manifest keys, new context members. So a host offering 1.N loads any plugin declaring 1.M with M <= N.
A new major version is a break; a host keeps loading the previous major for at least two releases.
"""

import re
from dataclasses import dataclass

_TEXT = re.compile(r"(\d{1,3})(?:\.(\d{1,3}))?")


@dataclass(frozen=True, slots=True, order=True)
class ApiVersion:
    major: int
    minor: int = 0

    @classmethod
    def parse(cls, raw: object) -> ApiVersion:
        """`1`, `"1"` or `"1.2"`. Raises ValueError with the reason."""
        if isinstance(raw, bool):
            raise ValueError("must be a version such as 1 or \"1.2\", not true/false")
        if isinstance(raw, int):
            if raw < 1:
                raise ValueError("must be 1 or higher")
            return cls(raw, 0)
        if isinstance(raw, str) and (found := _TEXT.fullmatch(raw.strip())):
            major, minor = int(found.group(1)), int(found.group(2) or 0)
            if major < 1:
                raise ValueError("must be 1 or higher")
            return cls(major, minor)
        raise ValueError(f"{raw!r} is not a version such as 1 or \"1.2\"")

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}"

    def loads(self, wanted: ApiVersion, *, previous_major: bool = False) -> bool:
        """Whether a host offering this version loads a plugin written against *wanted*."""
        if wanted.major == self.major:
            return wanted.minor <= self.minor
        return previous_major and wanted.major == self.major - 1


API_VERSION = ApiVersion(1, 6)
"""The API this SDK describes. Hermes offers the API of the SDK it ships. 1.1 added provider transports and
sign-in (`hermes_plugin.provider`). 1.2 added message preparation for chat endpoints. 1.3 added curator reports.
1.4 added `Plugin.home`, the profile's directory. 1.5 adds the gateway's `[[http]]` routes (`hermes_plugin.http`).
1.6 adds the terminal, delegation and browser-page backend families (`hermes_plugin.terminal`, `.delegation`,
`.browser`), backend selection (`Plugin.backends`), what the in-scope ports of `main`'s plugins need of the handle,
and, for the mobile app connector, `Sessions.silent_runs`."""
