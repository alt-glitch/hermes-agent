"""Imported by `main`'s launcher, never by this tree: finish an interrupted move to this tree.

`main`'s `<checkout>/.hermes/bin/hermes` imports `hermes_bootstrap` from the checkout root before
anything else. Once the checkout holds this tree that launcher can only still exist if the update
that moved it was interrupted; `hermes.services.update`'s hand-over installs this tree and replaces
the process with the new launcher. This path is a contract with `main`'s launchers: keep it.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT / "src"))
from hermes.services.update import handover_main  # noqa: E402

handover_main(_ROOT)
