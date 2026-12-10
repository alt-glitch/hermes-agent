"""The machine the tools run on: the runtime environment block and the Python toolchain line.

Old source: `agent/prompt_builder.py:907-1033` and `agent/environment_probe.py`. A local
backend gets host OS, home, cwd and the scratch dir; a remote backend gets only the backend
(the host's facts would mislead). WSL and the embedder's hint (`HERMES_ENVIRONMENT_HINT`,
then `agent.environment_hint`) are appended.
"""
from __future__ import annotations

import platform as host
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor

from hermes_agent.agent.prompt import texts
from hermes_agent.agent.prompt.facts import Facts
from hermes_core import platform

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
    """The live `uname` probe through the backend is not ported (it builds a throwaway sandbox);
    this is the old text for a probe that did not answer."""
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


def toolchain_line(environ: Mapping[str, str]) -> str:
    """One line about Python tooling when something would trip the model (no pip module, pip
    bound to another Python, PEP 668 without uv); "" when clean. The probes run in parallel."""
    with ThreadPoolExecutor(4) as pool:
        py3 = pool.submit(_run, environ, "python3", "-c", _PY_VERSION)
        py = pool.submit(_run, environ, "python", "-c", _PY_VERSION)
        pip = pool.submit(_run, environ, "pip", "--version")
        py3_pip = pool.submit(_run, environ, "python3", "-m", "pip", "--version")
        pep668 = pool.submit(_run, environ, "python3", "-c", _PEP668)
        py3_ver, py_ver = py3.result() or None, py.result() or None
        pip_out = pip.result() or ""
        has_pip = py3_ver is not None and py3_pip.result() is not None
        pep = py3_ver is not None and (pep668.result() or "") == "yes"
    pip_for = pip_out.rsplit("(python ", 1)[1][:-1].strip() if "(python " in pip_out and pip_out.endswith(")") else None
    has_uv = platform.which("uv", platform.Search.for_child(environ)) is not None
    mismatch = bool(pip_for and py3_ver and not py3_ver.startswith(pip_for))
    if py3_ver is not None and has_pip and not mismatch and (not pep or has_uv):
        return ""
    bits = [f"python3={py3_ver}" + ("" if has_pip else " (no pip module)") if py3_ver else "python3=missing"]
    if py_ver and py_ver != py3_ver:
        bits.append(f"python={py_ver}")
    elif not py_ver and py3_ver:
        bits.append("python=missing (use python3)")
    if pip_for:
        if mismatch:
            bits.append(f"pip→python{pip_for} (mismatch)")
        elif not has_pip:
            bits.append(f"pip→python{pip_for}")
    elif not has_pip:
        bits.append("pip=missing")
    if pep:
        bits.append("PEP 668=yes (use venv or uv)")
    if has_uv:
        bits.append("uv=installed")
    return "Python toolchain: " + ", ".join(bits) + "."
