"""Run by `main`'s `hermes update` after it moved the checkout to this tree; nothing else runs it.

`main`'s updater executes `<checkout>/hermes_cli/update_completion.py REQUEST RESULT` by path, with
its store Python under `-I -S`, and reads RESULT. The work is `hermes.services.update`'s bridge.
This path is a contract with every `main` install in the field: do not move or rename it.
"""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from hermes.services.update import bridge_main

    sys.exit(bridge_main(sys.argv[1:]))
