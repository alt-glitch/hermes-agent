"""The `hermes` launcher's first step, run by the store Python before any dependency exists.

    hermes pm ...   pm itself, in this interpreter: it needs no environment, so a broken or
                    missing one can always be repaired
    hermes ...      read the venv selection, lease it, re-read (formal `GenerationGcNew`), check
                    the generation was built for this interpreter's ABI (PM-12) and from the
                    current inputs (else install first), then exec the generation's `hermes`
                    with the lease's descriptor inherited: the lease lives exactly as long as
                    the process does

The launcher script runs `<python> -I -c "<put src on sys.path>; from pm.environments.boot import main; main()"`.
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pm.environments.generation import Generation
    from pm.layout import Layout

_ROOT_OPTIONS_WITH_VALUE = frozenset({"-p", "--profile"})


def pm_arguments(argv: list[str]) -> list[str] | None:
    """The arguments after `pm` when this invocation is `hermes [-p NAME] pm ...`, else None."""
    index = 0
    while index < len(argv) and argv[index] in _ROOT_OPTIONS_WITH_VALUE:
        index += 2
    return argv[index + 1:] if index < len(argv) and argv[index] == "pm" else None


def _stamp(layout: Layout, generation: str) -> list[object]:
    """What a launch can check in a few stats: the selected generation and the size and mtime of
    every file its inputs are read from."""
    files = [layout.checkout / "uv.lock", layout.checkout / "pyproject.toml", layout.lock_file,
             layout.state / "state.json"]
    stats = []
    for path in files:
        try:
            info = path.stat()
            stats.append([str(path), info.st_size, info.st_mtime_ns])
        except OSError:
            stats.append([str(path), None, None])
    return [generation, stats]


def _ensure_current(layout: Layout) -> Generation | None:
    """The selected generation when it matches this checkout's inputs and this interpreter, else
    None after an install attempt that did not produce one. The full comparison (lock, records,
    inputs digest) runs only when the stamp of the last good comparison no longer matches."""
    from pm.disk.fs import read_state, write_if_changed
    from pm.environments.generation import Family

    family = Family(layout.venv_family)
    selected = family.selected()
    marker = layout.venv_family / "boot-stamp.json"
    if selected is not None and read_state(marker, lambda v: v) == _stamp(layout, selected.id):
        return selected
    from pm.environments.install import Session
    from pm.environments.venv import current_abi

    session = Session(layout, say=lambda line: print(line, file=sys.stderr))
    state, records = session.state_dir.read(), session.store.read()
    if selected is not None and selected.manifest.get("abi") == current_abi() and session.venv_current(state, records):
        import json

        with contextlib.suppress(OSError):
            write_if_changed(marker, json.dumps(_stamp(layout, selected.id)).encode())
        return selected
    print("Hermes's dependencies changed; installing them…", file=sys.stderr)
    from pm.cli import main as pm_main

    with _stdout_to_stderr():
        if pm_main(["install"]) != 0:
            return None
    return Family(layout.venv_family).selected()


class _stdout_to_stderr:
    def __enter__(self) -> None:
        sys.stdout.flush()
        self.saved = os.dup(1)
        os.dup2(2, 1)

    def __exit__(self, *_exc: object) -> None:
        sys.stdout.flush()
        os.dup2(self.saved, 1)
        os.close(self.saved)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    pm_args = pm_arguments(args)
    if pm_args is not None:
        from pm.cli import main as pm_main

        return pm_main(pm_args)
    from pm.environments.generation import Family
    from pm.layout import Layout
    from pm.environments.venv import current_abi

    layout = Layout.resolve()
    family = Family(layout.venv_family)
    if layout.environ.get("HERMES_PM_NO_SYNC") != "1" and _ensure_current(layout) is None:
        print("✗ Hermes's Python environment is not installed; run `hermes pm install`", file=sys.stderr)
        return 1
    booted = family.boot()
    if booted is None:
        print("✗ Hermes's Python environment is not installed; run `hermes pm install`", file=sys.stderr)
        return 1
    generation, lease = booted
    if generation.manifest.get("abi") != current_abi():
        print(f"✗ the selected environment was built for {generation.manifest.get('abi')}, not this "
              f"Python ({current_abi()}); run `hermes pm repair`", file=sys.stderr)
        return 1
    with contextlib.suppress(OSError):
        os.utime(lease.path)  # when this install was last used, for `pm gc`'s retention
    scripts = generation.venv / ("Scripts" if os.name == "nt" else "bin")
    command = [str(scripts / ("hermes.exe" if os.name == "nt" else "hermes")), *args]
    env = {**os.environ, "HERMES_GENERATION": str(generation.path)}
    if os.name == "nt":
        import subprocess

        return subprocess.call(command, env=env)  # the lease is held by this process meanwhile
    os.set_inheritable(lease.fd, True)
    os.execve(command[0], command, env)
    return 1  # not reached


def launcher_command(python: Path, src: Path) -> list[str]:
    """The argv a launcher script runs (before the user's arguments)."""
    snippet = f"import sys; sys.path.insert(0, {str(src)!r}); from pm.environments.boot import main; sys.exit(main())"
    return [str(python), "-I", "-c", snippet]
