"""Run code in the frozen baseline tree and compare it with this tree.

``HERMES_BASELINE`` is the command prefix that runs the baseline interpreter, for example
``/home/dev/workspaces/_refs/b.sh <baseline venv>/bin/python``. Tests in this directory skip when it
is unset. Inputs go to the baseline as one JSON document on stdin and come back as JSON on stdout,
so a test pays the baseline's startup once per batch, not once per case.
"""

import json
import os
import shlex
import subprocess
import tempfile
from typing import Any

import pytest

requires_baseline = pytest.mark.skipif(
    not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set")


def run_baseline(code: str, payload: object, *, home: str | None = None, timeout: float = 600) -> Any:
    """Run ``code`` in the baseline interpreter with ``payload`` as JSON on stdin.

    ``code`` reads ``json.load(sys.stdin)`` and prints one JSON document. It runs with the baseline
    tree as its working directory and a fresh ``HERMES_HOME`` unless ``home`` is given.
    """
    prefix = shlex.split(os.environ["HERMES_BASELINE"])
    with tempfile.TemporaryDirectory(prefix="hermes-baseline-") as tmp:
        env = dict(os.environ)
        env["BENCH_HOME"] = home or os.path.join(tmp, "home")
        env["HERMES_HOME"] = env["BENCH_HOME"]
        env["HERMES_RUNTIME_DIR"] = os.path.join(tmp, "rt")
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [*prefix, "-c", code], input=json.dumps(payload), capture_output=True, text=True,
            env=env, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"baseline exited {proc.returncode}:\n{proc.stderr[-4000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])
