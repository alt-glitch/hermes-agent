"""PM-12: a generation runs only under the interpreter ABI it was built for, and no
interpreter-steering variable reaches a child pm starts.

The launcher's boot (`pm.environments.boot.main`, a real subprocess) is given a selected generation whose
manifest records a generated ABI tag (implementation and cache tag, ABI flags such as the
free-threaded `t`, platform, libc). It runs the generation's `hermes` exactly when the tag is the
running interpreter's own.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from pm.layout import install_key
from pm.environments.venv import child_env, current_abi

SRC = Path(__file__).resolve().parents[2] / "src"
CHECKOUT = SRC.parent
CURRENT = current_abi()


@st.composite
def abi_tags(draw: st.DrawFn) -> str:
    if draw(st.booleans()):
        return CURRENT
    cache, flags, plat, libc = CURRENT.split("-", 3)[0], "", "linux-x86_64", "glibc"
    cache = draw(st.sampled_from([cache, "cpython-313", "pypy314", "cpython-314"]))
    flags = draw(st.sampled_from(["", "t", "d"]))
    plat = draw(st.sampled_from([plat, "linux-aarch64", "macosx-11.0-arm64"]))
    libc = draw(st.sampled_from(["glibc", "musl", "none"]))
    return "-".join((cache, flags, plat, libc))


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(abi_tags())
@example(CURRENT.replace("cpython-314--", "cpython-314-t-"))  # main compared major.minor only: 3.14t loaded 3.14
def test_a_generation_runs_only_under_its_own_abi(tag: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        family = home / "installs" / install_key(CHECKOUT) / "venv"
        generation = family / "g1"
        scripts = generation / "venv" / "bin"
        scripts.mkdir(parents=True)
        (scripts / "hermes").write_text("#!/bin/sh\necho ran\n")
        (scripts / "hermes").chmod(0o755)
        (generation / "manifest.json").write_text(f'{{"inputs": "x", "abi": "{tag}"}}')
        (family / "selected.json").write_text('{"generation": "g1", "token": 1, "retired": {}}')
        env = {**os.environ, "HERMES_HOME": str(home), "HERMES_PM_NO_SYNC": "1", "PYTHONPATH": str(SRC)}
        result = subprocess.run([sys.executable, "-c", "import sys; from pm.environments.boot import main; sys.exit(main([]))"],
                                env=env, capture_output=True, text=True, timeout=60)
        assert (result.stdout.strip() == "ran") == (tag == CURRENT), (tag, result.stdout, result.stderr)


STEERING = ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONNOUSERSITE", "VIRTUAL_ENV", "CONDA_PREFIX",
            "UV_PROJECT_ENVIRONMENT", "UV_PYTHON", "UV_SYSTEM_PYTHON", "__PYVENV_LAUNCHER__", "PYTHONEXECUTABLE"]


@given(st.dictionaries(st.sampled_from([*STEERING, "HOME", "PATH", "UV_INDEX_URL", "HTTPS_PROXY"]),
                       st.text(min_size=1, max_size=10), max_size=10))
def test_children_never_inherit_interpreter_steering(parent: dict[str, str]) -> None:
    env = child_env(parent, uv_cache=Path("/cache"))
    assert not {k for k in env if k in STEERING}
    for kept in ("HOME", "PATH", "UV_INDEX_URL", "HTTPS_PROXY"):
        assert env.get(kept) == parent.get(kept)
