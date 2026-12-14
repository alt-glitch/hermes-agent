"""Put this folder on PYTHONPATH with HERMES_SQLTRACE=<folder>: every Python process started under it
(and its children that keep the environment) traces its SQL to <folder>/<pid>.jsonl (`sqltrace`)."""

import os
import sys

_folder = os.environ.get("HERMES_SQLTRACE")
if _folder:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import sqltrace

    sqltrace.install(os.path.join(_folder, f"{os.getpid()}.jsonl"))
    sys.path.pop()
