"""The machine the tools run on: the runtime environment block and the Python toolchain line.

A local backend gets host OS, home, cwd and the scratch dir; a remote backend gets only the
backend (the host's facts would mislead). WSL and the embedder's hint (`HERMES_ENVIRONMENT_HINT`,
then `agent.environment_hint`) are appended.
"""
from __future__ import annotations

import platform as host
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from hermes.agent.prompt import _texts as texts
from hermes.agent.prompt.facts import Facts
from hermes.core import platform

# Used when the live backend probe is unavailable: only what the backend choice implies.
_BACKEND_DESCRIPTIONS = {
    "docker": "a Docker container (Linux)", "modal": "a Modal sandbox (Linux)",
    "managed_modal": "a managed Modal sandbox (Linux)", "daytona": "a Daytona workspace (Linux)",
    "vercel_sandbox": "a Vercel sandbox (Linux)", "ssh": "a remote host reached over SSH (likely Linux)",
}
_PY_VERSION = "import sys; print('.'.join(map(str, sys.version_info[:3])))"
_PEP668 = ("import os; print('yes' if os.path.exists(os.path.join("
           "os.path.dirname(os.__file__), 'EXTERNALLY-MANAGED')) else 'no')")


def _host_name() -> str:
    if platform.is_wsl():
        return "WSL (Windows Subsystem for Linux)"
    if sys.platform == "win32":
        try:  # platform.release() says "10" on Windows 11 too; 11 is build >= 22000
            return f"Windows ({'11' if sys.getwindowsversion().build >= 22000 else '10'})"  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return f"Windows ({host.release()})"
    if sys.platform == "darwin":
        return f"macOS ({host.mac_ver()[0] or host.release()})"
    return f"{host.system()} ({host.release()})"


def _local_hints(facts: Facts) -> list[str]:
    i = facts.inputs
    lines = [f"Host: {_host_name()}", f"User home directory: {facts.user_home}",
             f"Current working directory: {i.cwd}",
             # Naming the scratch dir is what makes the TMPDIR export a habit rather than a hidden default.
             f"Scratch directory: {i.scratch} (TMPDIR points here; write temporary files "
             "and probes there, never under the system temp dir; entries idle for 24h are pruned)"]
    if not (sys.platform == "win32" and not facts.wsl):
        return ["\n".join(lines)]
    return ["\n".join([*lines, texts.WINDOWS_HOSTNAME_NOTE]), texts.WINDOWS_BASH_HINT]


def _remote_hint(backend: str) -> str:
    """This build does not probe a remote backend (that builds a throwaway sandbox), so the block
    says what it says when a probe does not answer."""
    description = _BACKEND_DESCRIPTIONS.get(backend) or f"a {backend} environment (likely Linux)"
    return (f"Terminal backend: {backend}. Your `terminal`, `read_file`, `write_file`, `patch`, and "
            f"`search_files` tools all operate inside {description} — NOT on the machine where Hermes itself runs. "
            f"The backend probe didn't respond at prompt-build time, so the sandbox's OS, current user, $HOME, and "
            f"working directory are unknown from here. If you need them, probe directly with a terminal call like "
            f"`uname -a && whoami && pwd`.")


def runtime_block(facts: Facts) -> str:
    hints = [_remote_hint(facts.backend)] if facts.remote else _local_hints(facts)
    if facts.wsl:
        hints.append(texts.WSL_HINT)
    embedder = (facts.inputs.environ.get("HERMES_ENVIRONMENT_HINT") or "").strip() or str(
        facts.agent("environment_hint", "") or "").strip()
    body = "\n\n".join(h for h in (*hints, embedder) if h)
    if not body:
        return ""
    # The heading delimits the block for later readers: embedder prose must not forge it.
    body = body.replace(texts.RUNTIME_HEADING, "> " + texts.RUNTIME_HEADING)
    return f"{texts.RUNTIME_HEADING}\n\n{body}\n\n{texts.RUNTIME_END}"


def toolchain(facts: Facts, precomputed: str | None) -> str:
    """The toolchain line for a local backend (`agent.environment_probe`, default on)."""
    if facts.remote or not facts.agent_flag("environment_probe"):
        return ""
    return toolchain_line(facts.inputs.environ) if precomputed is None else precomputed


def _run(environ: Mapping[str, str], binary: str, *args: str) -> str | None:
    """stdout of `binary args` found on *environ*'s PATH, None unless it exits 0 within 3 s.
    Output goes through files, not pipes: a launcher's surviving grandchild holding a pipe
    would make the wait unbounded."""
    path = platform.which(binary, platform.Search.for_child(environ))
    if path is None:
        return None
    try:
        with tempfile.TemporaryFile() as out:
            done = subprocess.run([path, *args], stdout=out, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                  env=dict(environ), timeout=3.0, check=False)
            out.seek(0)
            text = out.read().decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return text if done.returncode == 0 else None


@dataclass(frozen=True, slots=True)
class _Toolchain:
    """What the shell the model drives finds for Python. Versions are None when absent."""

    python3: str | None
    python: str | None
    pip_module: bool          # `python3 -m pip` works
    pip_for: str | None       # the Python the bare `pip` script belongs to
    pep668: bool              # python3 refuses `pip install` outside a venv
    uv: bool

    @property
    def mismatch(self) -> bool:
        return bool(self.pip_for and self.python3 and not self.python3.startswith(self.pip_for))

    def line(self) -> str:
        """One line naming what would trip the model, "" when nothing would."""
        if self.python3 is not None and self.pip_module and not self.mismatch and (not self.pep668 or self.uv):
            return ""
        notes = [self._python3_note()]
        if self.python and self.python != self.python3:
            notes.append(f"python={self.python}")
        elif not self.python and self.python3:
            notes.append("python=missing (use python3)")
        if self.pip_for and (self.mismatch or not self.pip_module):
            notes.append(f"pip→python{self.pip_for}" + (" (mismatch)" if self.mismatch else ""))
        elif not self.pip_for and not self.pip_module:
            notes.append("pip=missing")
        if self.pep668:
            notes.append("PEP 668=yes (use venv or uv)")
        if self.uv:
            notes.append("uv=installed")
        return "Python toolchain: " + ", ".join(notes) + "."

    def _python3_note(self) -> str:
        if self.python3 is None:
            return "python3=missing"
        return f"python3={self.python3}" + ("" if self.pip_module else " (no pip module)")


def toolchain_line(environ: Mapping[str, str]) -> str:
    """The Python toolchain line for the shell *environ* describes; the probes run in parallel."""
    return _probe(environ).line()


def _probe(environ: Mapping[str, str]) -> _Toolchain:
    with ThreadPoolExecutor(4) as pool:
        python3 = pool.submit(_run, environ, "python3", "-c", _PY_VERSION)
        python = pool.submit(_run, environ, "python", "-c", _PY_VERSION)
        pip = pool.submit(_run, environ, "pip", "--version")
        pip_module = pool.submit(_run, environ, "python3", "-m", "pip", "--version")
        pep668 = pool.submit(_run, environ, "python3", "-c", _PEP668)
        version3 = python3.result() or None
        pip_out = pip.result() or ""
        return _Toolchain(
            python3=version3, python=python.result() or None,
            pip_module=version3 is not None and pip_module.result() is not None,
            # `pip 24.0 from ... (python 3.12)`
            pip_for=pip_out.rsplit("(python ", 1)[1][:-1].strip() if "(python " in pip_out and pip_out.endswith(")")
            else None,
            pep668=version3 is not None and pep668.result() == "yes",
            uv=platform.which("uv", platform.Search.for_child(environ)) is not None)
