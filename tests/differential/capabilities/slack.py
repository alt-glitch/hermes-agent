"""slack: not written yet (a helper fills this module in)."""

from capabilities.harness import Rig, Step

PLATFORM = "slack"
CASES: dict[str, Step] = {}
RIG: Rig | None = None
