"""What the app resolver's `inspect` and `probe` tiers report.

`inspect` may open files and call OS APIs in-process. `probe` re-reads the app's runtime file on
every call and never connects: the one effort any caller asks for is `Effort.LOCAL`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from hermes_platform.resolver.core import Observation


class Effort(Enum):
    LOCAL = "local"


@dataclass(frozen=True)
class Inspection:
    version: Observation[str]


@dataclass(frozen=True)
class Probe:
    running: Observation[bool]
    endpoint: Observation[str]

    def __bool__(self) -> bool:
        raise TypeError("Probe is not a boolean; read .running/.endpoint")
