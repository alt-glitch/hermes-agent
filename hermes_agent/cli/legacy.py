"""The one seam to the old tree: hand this process to the old `hermes_cli.main` with argv untouched.

Nothing else under `hermes_agent/` reaches the old code. The old entry runs exactly as it did when
it was the console script (its import-time startup reads `sys.argv`, which the new entry never
changes), so a command not yet written anew behaves as before. Delete this module, and the
`legacy` rows, when the last command moves.
"""

from __future__ import annotations

import importlib

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import NoReturn

OLD_ENTRY = "hermes_cli.main"


def run() -> NoReturn:
    raise SystemExit(importlib.import_module(OLD_ENTRY).main())
